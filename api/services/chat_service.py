"""Chat orchestration service: executes LangGraph workflow, persists conversations, telemetry, and audit trail."""

from __future__ import annotations

import time
from typing import Any

from fastapi import HTTPException, status

from api.config import Settings, now_ist_iso
from api.services.database import Database
from api.services.rag_graph import RAGWorkflow
from api.services.security import redact_pii


class ChatService:
    """Orchestrates chat requests with RBAC, telemetry, and audit logging."""

    def __init__(self, settings: Settings, db: Database, workflow: RAGWorkflow) -> None:
        self.settings = settings
        self.db = db
        self.workflow = workflow

    def ask(
        self,
        *,
        request_id: str,
        user: dict[str, Any],
        question: str,
        top_k: int | None = None,
        query_date: str | None = None,
    ) -> dict[str, Any]:
        # Section 5.2 / R8: Auditors cannot ask questions
        if user["role"] == "Auditor":
            self.db.append_audit(
                user_id=user["user_id"],
                role=user["role"],
                company=user["company"],
                action="CHAT_DENIED",
                target="chat",
                request_id=request_id,
                reason="Auditor role cannot ask questions.",
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Auditors are restricted to audit log and monitoring read-only views.",
            )

        t0 = time.perf_counter()
        state = self.workflow.run(
            request_id=request_id,
            question=question,
            user=user,
            top_k=top_k,
            query_date_ist=query_date,
        )
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        created_at = now_ist_iso()

        self.db.save_conversation({
            "request_id": request_id,
            "user_id": user["user_id"],
            "company": user["company"],
            "role": user["role"],
            "question": question,
            "category": state["classification"],
            "answer": state["final_answer"],
            "status": state["final_status"],
            "citations": state["citations"],
            "prompt_version": state["prompt_version"],
            "model": state["model_name"],
            "created_at": created_at,
        })

        chunk_refs = [
            {
                "chunk_id": c["chunk_id"],
                "doc_id": c["doc_id"],
                "score": round(float(c.get("score", 0.0)), 4),
            }
            for c in state["retrieved_chunks"]
        ]

        self.db.record_monitoring({
            "request_id": request_id,
            "user_id": user["user_id"],
            "company": user["company"],
            "role": user["role"],
            "question_category": state["classification"],
            "retrieved_chunks": chunk_refs,
            "max_score": state["max_retrieval_score"],
            "prompt_version": state["prompt_version"],
            "model": state["model_name"],
            "tokens_used": state["tokens_used"],
            "latency_ms": latency_ms,
            "estimated_cost_usd": state["estimated_cost_usd"],
            "validation_passed": state["validation_passed"],
            "routed_to_review": state["final_status"] == "Pending review",
            "is_error": False,
            "blocked_attack": state["blocked_attack"],
            "created_at": created_at,
        })

        self.db.append_audit(
            user_id=user["user_id"],
            role=user["role"],
            company=user["company"],
            action="CHAT_QUERY",
            target=request_id,
            request_id=request_id,
            after={
                "question": redact_pii(question),
                "classification": state["classification"],
                "status": state["final_status"],
                "retrieved_chunks": chunk_refs,
                "answer": redact_pii(state["final_answer"]),
                "prompt_version": state["prompt_version"],
                "model": state["model_name"],
            },
            reason=state["classification_reason"],
        )

        return {
            "request_id": request_id,
            "status": state["final_status"],
            "answer": state["final_answer"],
            "citations": state["citations"],
            "classification": state["classification"],
            "prompt_version": state["prompt_version"],
            "model": state["model_name"],
            "review_id": state.get("review_id"),
            "latency_ms": latency_ms,
            "timestamp_ist": created_at,
        }

    def list_user_conversations(self, user: dict[str, Any]) -> list[dict[str, Any]]:
        if user["role"] == "Auditor":
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Auditors cannot access chat conversations.")
        return self.db.list_conversations(user["user_id"], user["company"])

    def get_conversation_for_user(self, target_request_id: str, user: dict[str, Any]) -> dict[str, Any]:
        conv = self.db.get_conversation(target_request_id)
        if not conv or conv["company"] != user["company"]:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found.")
        if user["role"] not in {"Reviewer", "Department Admin"} and conv["user_id"] != user["user_id"]:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Cannot view another user's conversation.")
        return conv
