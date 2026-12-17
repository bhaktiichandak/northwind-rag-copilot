"""Human review queue service (R1/R4): enforces Reviewer company isolation and audit trail."""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException, status

from api.config import now_ist_iso
from api.services.database import Database
from api.services.security import redact_pii


class ReviewService:
    """Manages listing and deciding pending human reviews."""

    def __init__(self, db: Database) -> None:
        self.db = db

    def list_reviews(self, user: dict[str, Any], status_filter: str | None = None) -> list[dict[str, Any]]:
        if user["role"] not in {"Reviewer", "Auditor"}:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only Reviewers (or Auditors read-only) can view the review queue.")
        return self.db.list_reviews(company=user["company"], status_filter=status_filter)

    def decide_review(
        self,
        *,
        request_id: str,
        user: dict[str, Any],
        review_id: str,
        decision: str,
        edited_answer: str | None,
        reviewer_note: str | None,
    ) -> dict[str, Any]:
        if user["role"] != "Reviewer":
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only a Reviewer can approve, edit, or reject reviews.")

        existing = self.db.get_review(review_id)
        if not existing:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Review item not found.")
        if existing["company"] != user["company"]:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Reviewers can only act on reviews for their own company.")
        if existing["decision"] != "Pending":
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"Review already decided ({existing['decision']}).")

        if decision == "Approved":
            final_answer = existing["draft_answer"]
            conv_status = "Answered"
        elif decision == "Edited":
            if not edited_answer or not edited_answer.strip():
                raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="edited_answer is required when decision is Edited.")
            final_answer = redact_pii(edited_answer.strip())
            conv_status = "Answered"
        elif decision == "Rejected":
            final_answer = "Your question was reviewed and rejected under company policy guidelines."
            conv_status = "Refused"
        else:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Invalid decision: {decision}")

        decided_at = now_ist_iso()
        updated = self.db.decide_review(
            review_id=review_id,
            decision=decision,
            final_answer=final_answer,
            reviewer_id=user["user_id"],
            decided_at=decided_at,
        )
        self.db.update_conversation_after_review(existing["request_id"], final_answer, conv_status)
        self.db.append_audit(
            user_id=user["user_id"],
            role=user["role"],
            company=user["company"],
            action=f"REVIEW_{decision.upper()}",
            target=review_id,
            request_id=request_id,
            before={"decision": "Pending", "draft_answer": existing["draft_answer"]},
            after={"decision": decision, "final_answer": final_answer, "target_request_id": existing["request_id"]},
            reason=reviewer_note,
        )
        assert updated is not None
        return updated
