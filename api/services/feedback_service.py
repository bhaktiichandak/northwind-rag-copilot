"""Feedback capture service (R5): links user ratings and comments to exact request ID, prompt version, and model."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import HTTPException, status

from api.config import now_ist_iso
from api.services.database import Database


class FeedbackService:
    """Stores and validates user feedback linked to chat conversations."""

    def __init__(self, db: Database) -> None:
        self.db = db

    def submit_feedback(
        self,
        *,
        current_request_id: str,
        user: dict[str, Any],
        target_request_id: str,
        rating: str,
        comment: str | None,
    ) -> dict[str, Any]:
        conv = self.db.get_conversation(target_request_id)
        if not conv or conv["company"] != user["company"]:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Target chat request_id not found for your company.")
        if user["role"] == "Auditor":
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Auditors cannot submit chat feedback.")

        feedback_id = f"FBK-{uuid.uuid4().hex[:12]}"
        created_at = now_ist_iso()
        record = {
            "feedback_id": feedback_id,
            "request_id": target_request_id,
            "user_id": user["user_id"],
            "company": user["company"],
            "rating": rating,
            "comment": comment.strip() if comment else None,
            "prompt_version": conv["prompt_version"],
            "model": conv["model"],
            "created_at": created_at,
        }
        self.db.create_feedback(record)
        self.db.append_audit(
            user_id=user["user_id"],
            role=user["role"],
            company=user["company"],
            action="FEEDBACK_SUBMITTED",
            target=target_request_id,
            request_id=current_request_id,
            after={"feedback_id": feedback_id, "rating": rating, "comment": record["comment"]},
        )
        return {
            "request_id": current_request_id,
            "feedback_id": feedback_id,
            "target_request_id": target_request_id,
            "rating": rating,
            "comment": record["comment"],
            "prompt_version": conv["prompt_version"],
            "model": conv["model"],
            "created_at": created_at,
        }
