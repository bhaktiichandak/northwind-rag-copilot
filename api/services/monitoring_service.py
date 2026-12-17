"""Monitoring telemetry aggregation service (R11 + R5 follow-ups)."""

from __future__ import annotations

from typing import Any

import numpy as np
from fastapi import HTTPException, status

from api.config import Settings
from api.services.database import Database


class MonitoringService:
    """Computes R11 monitoring metrics scoped to the caller's company."""

    def __init__(self, settings: Settings, db: Database) -> None:
        self.settings = settings
        self.db = db

    def get_summary(self, user: dict[str, Any]) -> dict[str, Any]:
        if user["role"] not in {"Auditor", "Department Admin", "Reviewer"}:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Monitoring view is restricted to Auditors, Reviewers, and Department Admins.",
            )

        company = user["company"]
        events = self.db.list_monitoring(company=company, limit=500)
        reviews = self.db.list_reviews(company=company, status_filter="Pending")
        feedbacks = self.db.list_feedback(company=company)
        followups = self.db.list_negative_feedback_followups(company=company)

        vol = len(events)
        if vol > 0:
            latencies = [float(e["latency_ms"]) for e in events]
            p95_latency = round(float(np.percentile(latencies, 95)), 2)
            total_cost = round(sum(float(e["estimated_cost_usd"]) for e in events), 6)
            avg_cost = round(total_cost / vol, 6)
            error_rate = round(sum(1 for e in events if e["is_error"]) / vol, 4)
            low_conf = sum(
                1 for e in events
                if e["question_category"] == "knowledge_base"
                and float(e["max_score"]) < self.settings.retrieval_confidence_threshold
            )
            blocked = sum(1 for e in events if e["blocked_attack"])
        else:
            p95_latency = 0.0
            total_cost = 0.0
            avg_cost = 0.0
            error_rate = 0.0
            low_conf = 0
            blocked = 0

        fb_total = len(feedbacks)
        helpful_cnt = sum(1 for f in feedbacks if f["rating"] == "helpful")
        fb_ratio = round(helpful_cnt / fb_total, 4) if fb_total > 0 else 1.0

        return {
            "company": company,
            "request_volume": vol,
            "p95_latency_ms": p95_latency,
            "avg_cost_per_answer_usd": avg_cost,
            "total_estimated_cost_usd": total_cost,
            "error_rate": error_rate,
            "low_confidence_retrievals": low_conf,
            "review_queue_size": len(reviews),
            "feedback_total": fb_total,
            "feedback_helpful_ratio": fb_ratio,
            "blocked_attacks": blocked,
            "negative_feedback_followups": followups,
            "recent_traces": events[:25],
        }
