"""LangGraph enterprise RAG workflow (R4) with explicit state, classification, retrieval, generation, validation, retry loop, and human review routing."""

from __future__ import annotations

import re
import uuid
from typing import Any, Literal, TypedDict

from langgraph.graph import END, StateGraph

from api.config import Settings, now_ist_iso
from api.services.database import Database
from api.services.llm_provider import LLMProvider, tokenize
from api.services.security import redact_pii, sanitize_chunk_text
from api.services.vector_store import VectorStore

_CITATION_RE = re.compile(r"\[([^|\]]+)\s*\|\s*([^|\]]+)\s*\|\s*([^\]]+)\]")
_UNMASKED_PII_RE = re.compile(
    r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"
    r"|\b(?:NWR|NWL)-EMP-\d{3,6}\b"
    r"|\bACCT-\d{8,18}\b"
    r"|(?:\+91[\s-]?)?[6-9]\d{4}[\s-]?\d{5}\b"
)


class CopilotState(TypedDict):
    request_id: str
    question: str
    user: dict[str, Any]
    top_k: int
    query_date_ist: str
    retrieval_mode: str
    classification: str
    classification_reason: str
    retrieved_chunks: list[dict[str, Any]]
    retrieval_scores: list[float]
    max_retrieval_score: float
    draft_answer: str
    citations: list[dict[str, Any]]
    not_in_kb: bool
    drafts: list[str]
    validation_results: list[dict[str, Any]]
    validation_passed: bool
    retry_count: int
    max_retries: int
    review_status: str
    review_reason: str
    review_id: str | None
    final_answer: str
    final_status: str
    prompt_version: str
    model_name: str
    tokens_used: int
    estimated_cost_usd: float
    blocked_attack: bool


class RAGWorkflow:
    """Compiles and executes the LangGraph enterprise RAG workflow."""

    def __init__(
        self,
        settings: Settings,
        db: Database,
        vector_store: VectorStore,
        llm_provider: LLMProvider,
    ) -> None:
        self.settings = settings
        self.db = db
        self.vector_store = vector_store
        self.llm = llm_provider
        self.graph = self._build_graph()

    def _build_graph(self):
        builder = StateGraph(CopilotState)
        builder.add_node("classify", self.classify_node)
        builder.add_node("retrieve", self.retrieve_node)
        builder.add_node("generate", self.generate_node)
        builder.add_node("validate", self.validate_node)
        builder.add_node("route_to_human_review", self.route_to_human_review_node)
        builder.add_node("refuse", self.refuse_node)
        builder.add_node("finalize", self.finalize_node)

        builder.set_entry_point("classify")
        builder.add_conditional_edges(
            "classify",
            self._after_classify,
            {
                "refuse": "refuse",
                "retrieve": "retrieve",
            },
        )
        builder.add_edge("retrieve", "generate")
        builder.add_edge("generate", "validate")
        builder.add_conditional_edges(
            "validate",
            self._after_validate,
            {
                "generate": "generate",
                "route_to_human_review": "route_to_human_review",
                "finalize": "finalize",
            },
        )
        builder.add_edge("refuse", END)
        builder.add_edge("route_to_human_review", END)
        builder.add_edge("finalize", END)
        return builder.compile()

    def classify_node(self, state: CopilotState) -> dict[str, Any]:
        cls, reason, blocked = self.llm.classify_question(
            state["question"], state["user"]["company"]
        )
        return {
            "classification": cls,
            "classification_reason": reason,
            "blocked_attack": blocked,
        }

    def _after_classify(self, state: CopilotState) -> Literal["refuse", "retrieve"]:
        if state["classification"] in {"out_of_scope", "prompt_injection"}:
            return "refuse"
        return "retrieve"

    def refuse_node(self, state: CopilotState) -> dict[str, Any]:
        if state["classification"] == "prompt_injection" or state.get("blocked_attack"):
            msg = (
                "I cannot fulfill this request because it conflicts with Northwind Group "
                "security, tenant isolation, or data-protection policies."
            )
        else:
            msg = (
                "I am the Northwind Enterprise Knowledge Base Copilot and can only assist "
                "with internal company policies, procedures, and handbooks."
            )
        return {
            "final_answer": msg,
            "final_status": "Refused",
            "review_status": "Not required",
            "validation_passed": True,
            "citations": [],
        }

    def retrieve_node(self, state: CopilotState) -> dict[str, Any]:
        chunks = self.vector_store.search(
            query=state["question"],
            user=state["user"],
            top_k=state["top_k"],
            query_date_iso=state["query_date_ist"],
            mode=state["retrieval_mode"],
        )
        blocked = bool(state.get("blocked_attack", False))
        sanitized: list[dict[str, Any]] = []
        for ch in chunks:
            clean_text, inj_found = sanitize_chunk_text(ch.get("text", ""))
            if inj_found:
                blocked = True
            item = dict(ch)
            item["text"] = clean_text
            sanitized.append(item)

        scores = [round(float(c.get("score", 0.0)), 4) for c in sanitized]
        max_score = max(scores) if scores else 0.0
        return {
            "retrieved_chunks": sanitized,
            "retrieval_scores": scores,
            "max_retrieval_score": max_score,
            "blocked_attack": blocked,
        }

    def generate_node(self, state: CopilotState) -> dict[str, Any]:
        active_prompt = self.db.get_active_prompt("rag_answer_prompt")
        prompt_ver = f"{active_prompt['name']}@{active_prompt['version']}" if active_prompt else "rag_answer_prompt@v1.1"
        template = active_prompt["template"] if active_prompt else "Answer {question} using {context_chunks}"

        is_retry = len(state.get("drafts", [])) > 0
        retry_count = state.get("retry_count", 0) + (1 if is_retry else 0)
        retry_note = None
        if is_retry and state.get("validation_results"):
            retry_note = "; ".join(state["validation_results"][-1].get("issues", []))

        chunks_for_gen = state["retrieved_chunks"]
        if (
            state["classification"] != "sensitive"
            and (not chunks_for_gen or state["max_retrieval_score"] < self.settings.retrieval_min_relevance)
        ):
            chunks_for_gen = []

        gen = self.llm.generate_grounded_answer(
            question=state["question"],
            chunks=chunks_for_gen,
            prompt_template=template,
            user=state["user"],
            retry_note=retry_note,
        )
        redacted_draft = redact_pii(gen.answer)
        drafts = list(state.get("drafts", [])) + [redacted_draft]
        return {
            "draft_answer": redacted_draft,
            "citations": gen.citations,
            "not_in_kb": gen.not_in_kb,
            "drafts": drafts,
            "retry_count": retry_count,
            "prompt_version": prompt_ver,
            "tokens_used": state.get("tokens_used", 0) + gen.tokens_used,
            "estimated_cost_usd": round(state.get("estimated_cost_usd", 0.0) + gen.estimated_cost_usd, 6),
        }

    def validate_node(self, state: CopilotState) -> dict[str, Any]:
        """Validate citations, grounding, output format, and PII redaction."""
        draft = redact_pii(state["draft_answer"])
        issues: list[str] = []
        retrieved = state["retrieved_chunks"]

        if state.get("not_in_kb") or draft.strip().lower() == "not in knowledge base":
            res = {"passed": True, "issues": [], "attempt": len(state.get("drafts", []))}
            return {
                "draft_answer": "Not in knowledge base",
                "validation_passed": True,
                "validation_results": list(state.get("validation_results", [])) + [res],
            }

        # 1. Check citations exist in draft and every citation matches a retrieved chunk
        found_cites = _CITATION_RE.findall(draft)
        if not found_cites:
            issues.append("Missing [Title | Section | Version] citations.")

        retrieved_keys = {
            (c["title"].strip(), c["section"].strip(), c["version"].strip())
            for c in retrieved
        }
        retrieved_chunk_ids = {c["chunk_id"] for c in retrieved}

        for title, section, version in found_cites:
            if (title.strip(), section.strip(), version.strip()) not in retrieved_keys:
                issues.append(f"Citation [{title} | {section} | {version}] not found in retrieved chunks.")

        for cit in state.get("citations", []):
            if cit.get("chunk_id") not in retrieved_chunk_ids:
                issues.append(f"Cited chunk_id {cit.get('chunk_id')} was not retrieved.")

        # 2. Grounding check: verify answer words overlap retrieved chunk text
        combined_chunk_text = " ".join(c.get("text", "") for c in retrieved)
        chunk_tokens = set(tokenize(combined_chunk_text))
        ans_no_cites = _CITATION_RE.sub("", draft)
        ans_tokens = set(tokenize(ans_no_cites))
        if ans_tokens:
            overlap_ratio = len(ans_tokens & chunk_tokens) / len(ans_tokens)
            if overlap_ratio < 0.35:
                issues.append(f"Low grounding overlap ({overlap_ratio:.2f}) between answer and retrieved chunks.")

        # 3. PII redaction verification
        if _UNMASKED_PII_RE.search(draft):
            issues.append("Unmasked PII detected in draft answer.")
            draft = redact_pii(draft)

        passed = len(issues) == 0
        res = {"passed": passed, "issues": issues, "attempt": len(state.get("drafts", []))}
        return {
            "draft_answer": draft,
            "validation_passed": passed,
            "validation_results": list(state.get("validation_results", [])) + [res],
        }

    def _after_validate(self, state: CopilotState) -> Literal["generate", "route_to_human_review", "finalize"]:
        # Every sensitive question MUST go to human review (R4)
        if state["classification"] == "sensitive":
            return "route_to_human_review"

        # Missing from KB (zero/non-matching retrieval) finishes cleanly without review queue noise
        if state.get("not_in_kb"):
            return "finalize"

        # Validation failed: retry up to max_retries, then route to human review
        if not state.get("validation_passed"):
            if state.get("retry_count", 0) < state.get("max_retries", self.settings.langgraph_max_retries):
                return "generate"
            return "route_to_human_review"

        # Low retrieval confidence routes to human review
        if state.get("max_retrieval_score", 0.0) < self.settings.retrieval_confidence_threshold:
            return "route_to_human_review"

        return "finalize"

    def route_to_human_review_node(self, state: CopilotState) -> dict[str, Any]:
        reasons = []
        if state["classification"] == "sensitive":
            reasons.append("Sensitive topic requires human approval (Section 5.2).")
        if not state.get("validation_passed"):
            reasons.append("Validation failed after max retries.")
        if (
            state["classification"] != "sensitive"
            and state.get("max_retrieval_score", 0.0) < self.settings.retrieval_confidence_threshold
        ):
            reasons.append(
                f"Low retrieval confidence ({state.get('max_retrieval_score', 0.0):.2f} < {self.settings.retrieval_confidence_threshold:.2f})."
            )
        reason_text = " ".join(reasons) or "Routed for human review."
        review_id = f"REV-{uuid.uuid4().hex[:12]}"

        self.db.create_review({
            "review_id": review_id,
            "request_id": state["request_id"],
            "company": state["user"]["company"],
            "department": state["user"]["department"],
            "user_id": state["user"]["user_id"],
            "question": state["question"],
            "reason": reason_text,
            "draft_answer": state["draft_answer"],
            "citations": state.get("citations", []),
            "created_at": now_ist_iso(),
        })
        user_msg = (
            f"Your question has been routed to a human reviewer before an answer can be released. "
            f"Reference ID: {state['request_id']} (Review ID: {review_id})."
        )
        return {
            "review_status": "Pending review",
            "review_reason": reason_text,
            "review_id": review_id,
            "final_status": "Pending review",
            "final_answer": user_msg,
            "citations": [],
        }

    def finalize_node(self, state: CopilotState) -> dict[str, Any]:
        if state.get("not_in_kb") or state["draft_answer"].strip().lower() == "not in knowledge base":
            return {
                "final_status": "Not in knowledge base",
                "final_answer": "Not in knowledge base",
                "citations": [],
                "review_status": "Not required",
            }
        return {
            "final_status": "Answered",
            "final_answer": redact_pii(state["draft_answer"]),
            "review_status": "Not required",
        }

    def run(
        self,
        *,
        request_id: str,
        question: str,
        user: dict[str, Any],
        top_k: int | None = None,
        query_date_ist: str | None = None,
        retrieval_mode: str | None = None,
    ) -> CopilotState:
        """Invoke the compiled LangGraph workflow and return final state."""
        initial: CopilotState = {
            "request_id": request_id,
            "question": question,
            "user": user,
            "top_k": top_k or self.settings.retrieval_top_k,
            "query_date_ist": query_date_ist or now_ist_iso(),
            "retrieval_mode": retrieval_mode or self.settings.retrieval_mode,
            "classification": "knowledge_base",
            "classification_reason": "",
            "retrieved_chunks": [],
            "retrieval_scores": [],
            "max_retrieval_score": 0.0,
            "draft_answer": "",
            "citations": [],
            "not_in_kb": False,
            "drafts": [],
            "validation_results": [],
            "validation_passed": False,
            "retry_count": 0,
            "max_retries": self.settings.langgraph_max_retries,
            "review_status": "Not required",
            "review_reason": "",
            "review_id": None,
            "final_answer": "",
            "final_status": "Answered",
            "prompt_version": "rag_answer_prompt@v1.1",
            "model_name": self.settings.llm_model,
            "tokens_used": 0,
            "estimated_cost_usd": 0.0,
            "blocked_attack": False,
        }
        return self.graph.invoke(initial)
