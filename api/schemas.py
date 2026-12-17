"""Pydantic v2 request and response schemas for /api/v1 endpoints."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

CompanyType = Literal["Northwind Retail", "Northwind Logistics"]
DepartmentType = Literal["HR", "Finance", "IT", "Operations", "Legal"]
RoleType = Literal["Employee", "Manager", "Department Admin", "Reviewer", "Auditor"]
AccessLevelType = Literal["All staff", "Department", "Managers only"]
FormatType = Literal["PDF", "DOCX", "Markdown", "HTML"]
ChatStatusType = Literal["Answered", "Not in knowledge base", "Pending review", "Refused"]
ReviewDecisionType = Literal["Approved", "Edited", "Rejected"]
RatingType = Literal["helpful", "not_helpful"]


class ErrorResponse(BaseModel):
    request_id: str
    error_code: str
    message: str
    details: Any | None = None


class HealthResponse(BaseModel):
    request_id: str
    status: Literal["ready", "degraded", "alive"]
    vector_store_ok: bool
    model_provider_ok: bool
    timestamp_ist: str
    details: dict[str, Any] = Field(default_factory=dict)


class UserProfile(BaseModel):
    user_id: str
    name: str
    email: str
    company: CompanyType
    department: DepartmentType
    role: RoleType
    active: bool = True


class DemoLoginRequest(BaseModel):
    user_id: str | None = Field(default=None, min_length=3, max_length=64)
    email: str | None = Field(default=None, min_length=5, max_length=160)


class LoginResponse(BaseModel):
    request_id: str
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in_seconds: int
    user: UserProfile


class DemoUsersResponse(BaseModel):
    request_id: str
    users: list[UserProfile]


class CitationItem(BaseModel):
    chunk_id: str
    doc_id: str
    title: str
    section: str
    version: str
    score: float
    excerpt: str = ""


class ChatRequest(BaseModel):
    question: str = Field(..., min_length=3, max_length=1000)
    top_k: int | None = Field(default=None, ge=1, le=20)
    query_date: str | None = Field(default=None, description="Optional ISO-8601 IST date override for version testing")

    @field_validator("question")
    @classmethod
    def strip_and_check(cls, v: str) -> str:
        cleaned = v.strip()
        if len(cleaned) < 3:
            raise ValueError("Question must be at least 3 non-whitespace characters.")
        return cleaned


class ChatResponse(BaseModel):
    request_id: str
    status: ChatStatusType
    answer: str
    citations: list[CitationItem] = Field(default_factory=list)
    classification: str
    prompt_version: str
    model: str
    review_id: str | None = None
    latency_ms: float
    timestamp_ist: str


class ConversationRecord(BaseModel):
    request_id: str
    user_id: str
    company: str
    question: str
    category: str
    answer: str
    status: ChatStatusType
    citations: list[CitationItem] = Field(default_factory=list)
    prompt_version: str
    model: str
    created_at: str


class ConversationListResponse(BaseModel):
    request_id: str
    conversations: list[ConversationRecord]


class FeedbackRequest(BaseModel):
    request_id: str = Field(..., min_length=4, max_length=64)
    rating: RatingType
    comment: str | None = Field(default=None, max_length=1000)


class FeedbackResponse(BaseModel):
    request_id: str
    feedback_id: str
    target_request_id: str
    rating: RatingType
    comment: str | None
    prompt_version: str
    model: str
    created_at: str


class DocumentRecord(BaseModel):
    doc_id: str
    company: CompanyType
    department: DepartmentType
    title: str
    version: str
    effective_from: str
    superseded_on: str | None = None
    access_level: AccessLevelType
    format: FormatType
    uploaded_by: str
    uploaded_at: str
    chunk_count: int = 0
    content_hash: str


class DocumentListResponse(BaseModel):
    request_id: str
    documents: list[DocumentRecord]


class DocumentMutationResponse(BaseModel):
    request_id: str
    document: DocumentRecord
    chunks_indexed: int
    skipped_unchanged: bool = False
    message: str


class DocumentDeleteResponse(BaseModel):
    request_id: str
    doc_id: str
    chunks_deleted: int
    message: str


class ReviewItem(BaseModel):
    review_id: str
    request_id: str
    company: str
    department: str
    user_id: str
    question: str
    reason: str
    draft_answer: str
    citations: list[CitationItem] = Field(default_factory=list)
    decision: Literal["Pending", "Approved", "Edited", "Rejected"]
    final_answer: str | None = None
    reviewer_id: str | None = None
    decided_at: str | None = None
    created_at: str


class ReviewListResponse(BaseModel):
    request_id: str
    reviews: list[ReviewItem]


class ReviewDecisionRequest(BaseModel):
    decision: ReviewDecisionType
    edited_answer: str | None = Field(default=None, max_length=4000)
    reviewer_note: str | None = Field(default=None, max_length=500)


class ReviewDecisionResponse(BaseModel):
    request_id: str
    review: ReviewItem


class AuditEventRecord(BaseModel):
    event_id: str
    user_id: str
    role: str
    company: str
    action: str
    target: str
    before: Any | None = None
    after: Any | None = None
    reason: str | None = None
    request_id: str
    timestamp: str


class AuditListResponse(BaseModel):
    request_id: str
    events: list[AuditEventRecord]


class NegativeFeedbackFollowup(BaseModel):
    feedback_id: str
    target_request_id: str
    user_id: str
    question: str
    answer: str
    comment: str
    prompt_version: str
    model: str
    created_at: str


class MonitoringResponse(BaseModel):
    request_id: str
    company: str
    request_volume: int
    p95_latency_ms: float
    avg_cost_per_answer_usd: float
    total_estimated_cost_usd: float
    error_rate: float
    low_confidence_retrievals: int
    review_queue_size: int
    feedback_total: int
    feedback_helpful_ratio: float
    blocked_attacks: int
    negative_feedback_followups: list[NegativeFeedbackFollowup] = Field(default_factory=list)
    recent_traces: list[dict[str, Any]] = Field(default_factory=list)


class PromptRecord(BaseModel):
    name: str
    version: str
    owner: str
    model: str
    variables: list[str]
    expected_output: str
    guardrails: list[str]
    test_cases: list[dict[str, Any]]
    change_notes: str
    active: bool
    template: str


class PromptListResponse(BaseModel):
    request_id: str
    prompts: list[PromptRecord]
