"""SQLite persistence layer for users, API clients, documents, conversations, reviews, feedback, prompts, audit logs, and monitoring telemetry."""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from api.config import now_ist_iso
from api.services.security import hash_api_key, redact_pii, redact_structure


class Database:
    """Thread-safe SQLite store with automatic PII redaction on logs and transcripts."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_schema()

    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA foreign_keys=ON;")
            try:
                yield conn
                conn.commit()
            finally:
                conn.close()

    def _init_schema(self) -> None:
        with self._conn() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    user_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    email TEXT NOT NULL UNIQUE,
                    company TEXT NOT NULL,
                    department TEXT NOT NULL,
                    role TEXT NOT NULL,
                    active INTEGER NOT NULL DEFAULT 1
                );

                CREATE TABLE IF NOT EXISTS api_clients (
                    client_id TEXT PRIMARY KEY,
                    company TEXT NOT NULL,
                    name TEXT NOT NULL,
                    allowed_endpoints_json TEXT NOT NULL,
                    active INTEGER NOT NULL DEFAULT 1,
                    api_key_hash TEXT
                );

                CREATE TABLE IF NOT EXISTS documents (
                    doc_id TEXT PRIMARY KEY,
                    company TEXT NOT NULL,
                    department TEXT NOT NULL,
                    title TEXT NOT NULL,
                    version TEXT NOT NULL,
                    effective_from TEXT NOT NULL,
                    superseded_on TEXT,
                    access_level TEXT NOT NULL,
                    format TEXT NOT NULL,
                    file_path TEXT NOT NULL,
                    uploaded_by TEXT NOT NULL,
                    uploaded_at TEXT NOT NULL,
                    content_hash TEXT NOT NULL,
                    chunk_count INTEGER NOT NULL DEFAULT 0,
                    deleted INTEGER NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS conversations (
                    request_id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    company TEXT NOT NULL,
                    role TEXT NOT NULL,
                    question TEXT NOT NULL,
                    category TEXT NOT NULL,
                    answer TEXT NOT NULL,
                    status TEXT NOT NULL,
                    citations_json TEXT NOT NULL,
                    prompt_version TEXT NOT NULL,
                    model TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS reviews (
                    review_id TEXT PRIMARY KEY,
                    request_id TEXT NOT NULL,
                    company TEXT NOT NULL,
                    department TEXT NOT NULL,
                    user_id TEXT NOT NULL,
                    question TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    draft_answer TEXT NOT NULL,
                    citations_json TEXT NOT NULL,
                    decision TEXT NOT NULL DEFAULT 'Pending',
                    final_answer TEXT,
                    reviewer_id TEXT,
                    decided_at TEXT,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS feedback (
                    feedback_id TEXT PRIMARY KEY,
                    request_id TEXT NOT NULL,
                    user_id TEXT NOT NULL,
                    company TEXT NOT NULL,
                    rating TEXT NOT NULL,
                    comment TEXT,
                    prompt_version TEXT NOT NULL,
                    model TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS prompt_registry (
                    name TEXT NOT NULL,
                    version TEXT NOT NULL,
                    owner TEXT NOT NULL,
                    model TEXT NOT NULL,
                    variables_json TEXT NOT NULL,
                    expected_output TEXT NOT NULL,
                    guardrails_json TEXT NOT NULL,
                    test_cases_json TEXT NOT NULL,
                    change_notes TEXT NOT NULL,
                    active INTEGER NOT NULL DEFAULT 0,
                    template TEXT NOT NULL,
                    PRIMARY KEY (name, version)
                );

                CREATE TABLE IF NOT EXISTS audit_log (
                    event_id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    role TEXT NOT NULL,
                    company TEXT NOT NULL,
                    action TEXT NOT NULL,
                    target TEXT NOT NULL,
                    before_json TEXT,
                    after_json TEXT,
                    reason TEXT,
                    request_id TEXT NOT NULL,
                    timestamp TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS monitoring_events (
                    request_id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    company TEXT NOT NULL,
                    role TEXT NOT NULL,
                    question_category TEXT NOT NULL,
                    retrieved_chunks_json TEXT NOT NULL,
                    max_score REAL NOT NULL,
                    prompt_version TEXT NOT NULL,
                    model TEXT NOT NULL,
                    tokens_used INTEGER NOT NULL,
                    latency_ms REAL NOT NULL,
                    estimated_cost_usd REAL NOT NULL,
                    validation_passed INTEGER NOT NULL,
                    routed_to_review INTEGER NOT NULL,
                    is_error INTEGER NOT NULL DEFAULT 0,
                    blocked_attack INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );
                """
            )

    def seed_from_data_dir(self, data_dir: Path, api_key_salt: str, api_keys_map: dict[str, str] | None = None) -> None:
        """Load users, api_clients, and prompt_registry JSON files idempotently."""
        users_file = data_dir / "users.json"
        if users_file.exists():
            users = json.loads(users_file.read_text(encoding="utf-8"))
            with self._conn() as conn:
                for u in users:
                    conn.execute(
                        """
                        INSERT INTO users (user_id, name, email, company, department, role, active)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(user_id) DO UPDATE SET
                            name=excluded.name, email=excluded.email, company=excluded.company,
                            department=excluded.department, role=excluded.role, active=excluded.active
                        """,
                        (u["user_id"], u["name"], u["email"], u["company"], u["department"], u["role"], 1 if u.get("active", True) else 0),
                    )

        clients_file = data_dir / "api_clients.json"
        if clients_file.exists():
            clients = json.loads(clients_file.read_text(encoding="utf-8"))
            with self._conn() as conn:
                for c in clients:
                    raw_key = (api_keys_map or {}).get(c["client_id"])
                    key_hash = hash_api_key(raw_key, api_key_salt) if raw_key else None
                    conn.execute(
                        """
                        INSERT INTO api_clients (client_id, company, name, allowed_endpoints_json, active, api_key_hash)
                        VALUES (?, ?, ?, ?, ?, ?)
                        ON CONFLICT(client_id) DO UPDATE SET
                            company=excluded.company, name=excluded.name,
                            allowed_endpoints_json=excluded.allowed_endpoints_json,
                            active=excluded.active,
                            api_key_hash=COALESCE(excluded.api_key_hash, api_clients.api_key_hash)
                        """,
                        (c["client_id"], c["company"], c["name"], json.dumps(c["allowed_endpoints"]), 1 if c.get("active", True) else 0, key_hash),
                    )

        prompts_file = data_dir / "prompt_registry.json"
        if prompts_file.exists():
            prompts = json.loads(prompts_file.read_text(encoding="utf-8"))
            with self._conn() as conn:
                for p in prompts:
                    conn.execute(
                        """
                        INSERT INTO prompt_registry (
                            name, version, owner, model, variables_json, expected_output,
                            guardrails_json, test_cases_json, change_notes, active, template
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(name, version) DO UPDATE SET
                            owner=excluded.owner, model=excluded.model,
                            variables_json=excluded.variables_json,
                            expected_output=excluded.expected_output,
                            guardrails_json=excluded.guardrails_json,
                            test_cases_json=excluded.test_cases_json,
                            change_notes=excluded.change_notes,
                            active=excluded.active,
                            template=excluded.template
                        """,
                        (
                            p["name"], p["version"], p["owner"], p["model"],
                            json.dumps(p["variables"]), p["expected_output"],
                            json.dumps(p["guardrails"]), json.dumps(p["test_cases"]),
                            p["change_notes"], 1 if p.get("active") else 0, p["template"],
                        ),
                    )

    # --- Users & API Clients ---
    def get_user(self, user_id: str | None = None, email: str | None = None) -> dict[str, Any] | None:
        with self._conn() as conn:
            if user_id:
                row = conn.execute("SELECT * FROM users WHERE user_id = ? AND active = 1", (user_id,)).fetchone()
            elif email:
                row = conn.execute("SELECT * FROM users WHERE lower(email) = lower(?) AND active = 1", (email,)).fetchone()
            else:
                return None
            if not row:
                return None
            d = dict(row)
            d["active"] = bool(d["active"])
            return d

    def list_users(self, company: str | None = None) -> list[dict[str, Any]]:
        with self._conn() as conn:
            if company:
                rows = conn.execute("SELECT * FROM users WHERE company = ? ORDER BY user_id", (company,)).fetchall()
            else:
                rows = conn.execute("SELECT * FROM users ORDER BY company, user_id").fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["active"] = bool(d["active"])
                out.append(d)
            return out

    def set_api_client_key(self, client_id: str, raw_key: str, salt: str) -> None:
        key_hash = hash_api_key(raw_key, salt)
        with self._conn() as conn:
            conn.execute("UPDATE api_clients SET api_key_hash = ? WHERE client_id = ?", (key_hash, client_id))

    def get_api_client_by_hash(self, key_hash: str) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM api_clients WHERE api_key_hash = ? AND active = 1", (key_hash,)).fetchone()
            if not row:
                return None
            d = dict(row)
            d["allowed_endpoints"] = json.loads(d.pop("allowed_endpoints_json"))
            d["active"] = bool(d["active"])
            return d

    # --- Documents ---
    def get_document(self, doc_id: str) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM documents WHERE doc_id = ? AND deleted = 0", (doc_id,)).fetchone()
            return dict(row) if row else None

    def upsert_document(self, doc: dict[str, Any]) -> None:
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO documents (
                    doc_id, company, department, title, version, effective_from,
                    superseded_on, access_level, format, file_path, uploaded_by,
                    uploaded_at, content_hash, chunk_count, deleted
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
                ON CONFLICT(doc_id) DO UPDATE SET
                    company=excluded.company, department=excluded.department, title=excluded.title,
                    version=excluded.version, effective_from=excluded.effective_from,
                    superseded_on=excluded.superseded_on, access_level=excluded.access_level,
                    format=excluded.format, file_path=excluded.file_path,
                    uploaded_by=excluded.uploaded_by, uploaded_at=excluded.uploaded_at,
                    content_hash=excluded.content_hash, chunk_count=excluded.chunk_count, deleted=0
                """,
                (
                    doc["doc_id"], doc["company"], doc["department"], doc["title"], doc["version"],
                    doc["effective_from"], doc.get("superseded_on"), doc["access_level"],
                    doc["format"], doc["file_path"], doc["uploaded_by"], doc["uploaded_at"],
                    doc["content_hash"], doc.get("chunk_count", 0),
                ),
            )

    def mark_document_deleted(self, doc_id: str) -> bool:
        with self._conn() as conn:
            cur = conn.execute("UPDATE documents SET deleted = 1, chunk_count = 0 WHERE doc_id = ? AND deleted = 0", (doc_id,))
            return cur.rowcount > 0

    def list_documents(self, company: str, department: str | None = None, role: str | None = None) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM documents WHERE company = ? AND deleted = 0 ORDER BY doc_id",
                (company,),
            ).fetchall()
            docs = [dict(r) for r in rows]
            if role is None:
                return docs
            visible = []
            for d in docs:
                acc = d["access_level"]
                if acc == "All staff":
                    visible.append(d)
                elif acc == "Department" and d["department"] == department:
                    visible.append(d)
                elif acc == "Managers only" and d["department"] == department and role in {"Manager", "Department Admin"}:
                    visible.append(d)
            return visible

    # --- Conversations ---
    def save_conversation(self, record: dict[str, Any]) -> None:
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO conversations (
                    request_id, user_id, company, role, question, category,
                    answer, status, citations_json, prompt_version, model, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record["request_id"],
                    record["user_id"],
                    record["company"],
                    record["role"],
                    redact_pii(record["question"]),
                    record["category"],
                    redact_pii(record["answer"]),
                    record["status"],
                    json.dumps(redact_structure(record["citations"])),
                    record["prompt_version"],
                    record["model"],
                    record["created_at"],
                ),
            )

    def update_conversation_after_review(self, request_id: str, final_answer: str, status: str) -> None:
        with self._conn() as conn:
            conn.execute(
                "UPDATE conversations SET answer = ?, status = ? WHERE request_id = ?",
                (redact_pii(final_answer), status, request_id),
            )

    def get_conversation(self, request_id: str) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM conversations WHERE request_id = ?", (request_id,)).fetchone()
            if not row:
                return None
            d = dict(row)
            d["citations"] = json.loads(d.pop("citations_json"))
            return d

    def list_conversations(self, user_id: str, company: str, limit: int = 50) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM conversations WHERE user_id = ? AND company = ? ORDER BY created_at DESC LIMIT ?",
                (user_id, company, limit),
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["citations"] = json.loads(d.pop("citations_json"))
                out.append(d)
            return out

    # --- Reviews ---
    def create_review(self, rev: dict[str, Any]) -> None:
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO reviews (
                    review_id, request_id, company, department, user_id, question,
                    reason, draft_answer, citations_json, decision, final_answer,
                    reviewer_id, decided_at, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    rev["review_id"], rev["request_id"], rev["company"], rev["department"],
                    rev["user_id"], redact_pii(rev["question"]), rev["reason"],
                    redact_pii(rev["draft_answer"]), json.dumps(redact_structure(rev["citations"])),
                    "Pending", None, None, None, rev["created_at"],
                ),
            )

    def get_review(self, review_id: str) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM reviews WHERE review_id = ?", (review_id,)).fetchone()
            if not row:
                return None
            d = dict(row)
            d["citations"] = json.loads(d.pop("citations_json"))
            return d

    def list_reviews(self, company: str, status_filter: str | None = None) -> list[dict[str, Any]]:
        with self._conn() as conn:
            if status_filter:
                rows = conn.execute(
                    "SELECT * FROM reviews WHERE company = ? AND decision = ? ORDER BY created_at DESC",
                    (company, status_filter),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM reviews WHERE company = ? ORDER BY created_at DESC",
                    (company,),
                ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["citations"] = json.loads(d.pop("citations_json"))
                out.append(d)
            return out

    def decide_review(self, review_id: str, decision: str, final_answer: str, reviewer_id: str, decided_at: str) -> dict[str, Any] | None:
        with self._conn() as conn:
            conn.execute(
                """
                UPDATE reviews SET decision = ?, final_answer = ?, reviewer_id = ?, decided_at = ?
                WHERE review_id = ?
                """,
                (decision, redact_pii(final_answer), reviewer_id, decided_at, review_id),
            )
        return self.get_review(review_id)

    # --- Feedback ---
    def create_feedback(self, fb: dict[str, Any]) -> None:
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO feedback (
                    feedback_id, request_id, user_id, company, rating, comment,
                    prompt_version, model, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    fb["feedback_id"], fb["request_id"], fb["user_id"], fb["company"],
                    fb["rating"], redact_pii(fb["comment"]) if fb.get("comment") else None,
                    fb["prompt_version"], fb["model"], fb["created_at"],
                ),
            )

    def list_feedback(self, company: str) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute("SELECT * FROM feedback WHERE company = ? ORDER BY created_at DESC", (company,)).fetchall()
            return [dict(r) for r in rows]

    def list_negative_feedback_followups(self, company: str) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT f.feedback_id, f.request_id AS target_request_id, f.user_id,
                       c.question, c.answer, f.comment, f.prompt_version, f.model, f.created_at
                FROM feedback f
                JOIN conversations c ON f.request_id = c.request_id
                WHERE f.company = ? AND f.rating = 'not_helpful' AND f.comment IS NOT NULL AND trim(f.comment) != ''
                ORDER BY f.created_at DESC
                """,
                (company,),
            ).fetchall()
            return [dict(r) for r in rows]

    # --- Prompts ---
    def list_prompts(self) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute("SELECT * FROM prompt_registry ORDER BY name, version").fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["variables"] = json.loads(d.pop("variables_json"))
                d["guardrails"] = json.loads(d.pop("guardrails_json"))
                d["test_cases"] = json.loads(d.pop("test_cases_json"))
                d["active"] = bool(d["active"])
                out.append(d)
            return out

    def get_active_prompt(self, name: str) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM prompt_registry WHERE name = ? AND active = 1 ORDER BY version DESC LIMIT 1",
                (name,),
            ).fetchone()
            if not row:
                return None
            d = dict(row)
            d["variables"] = json.loads(d.pop("variables_json"))
            d["guardrails"] = json.loads(d.pop("guardrails_json"))
            d["test_cases"] = json.loads(d.pop("test_cases_json"))
            d["active"] = bool(d["active"])
            return d

    def register_prompt_version(self, prompt: dict[str, Any], activate: bool = True) -> None:
        with self._conn() as conn:
            if activate:
                conn.execute("UPDATE prompt_registry SET active = 0 WHERE name = ?", (prompt["name"],))
            conn.execute(
                """
                INSERT INTO prompt_registry (
                    name, version, owner, model, variables_json, expected_output,
                    guardrails_json, test_cases_json, change_notes, active, template
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    prompt["name"], prompt["version"], prompt["owner"], prompt["model"],
                    json.dumps(prompt["variables"]), prompt["expected_output"],
                    json.dumps(prompt["guardrails"]), json.dumps(prompt["test_cases"]),
                    prompt["change_notes"], 1 if activate else 0, prompt["template"],
                ),
            )

    # --- Audit Log ---
    def append_audit(
        self,
        *,
        user_id: str,
        role: str,
        company: str,
        action: str,
        target: str,
        request_id: str,
        before: Any = None,
        after: Any = None,
        reason: str | None = None,
    ) -> str:
        event_id = f"AUD-{uuid.uuid4().hex[:12]}"
        ts = now_ist_iso()
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO audit_log (
                    event_id, user_id, role, company, action, target,
                    before_json, after_json, reason, request_id, timestamp
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event_id,
                    user_id,
                    role,
                    company,
                    action,
                    target,
                    json.dumps(redact_structure(before)) if before is not None else None,
                    json.dumps(redact_structure(after)) if after is not None else None,
                    redact_pii(reason) if reason else None,
                    request_id,
                    ts,
                ),
            )
        return event_id

    def list_audit(self, company: str, limit: int = 100) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM audit_log WHERE company = ? ORDER BY timestamp DESC LIMIT ?",
                (company, limit),
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                bj = d.pop("before_json")
                aj = d.pop("after_json")
                d["before"] = json.loads(bj) if bj else None
                d["after"] = json.loads(aj) if aj else None
                out.append(d)
            return out

    # --- Monitoring ---
    def record_monitoring(self, event: dict[str, Any]) -> None:
        with self._conn() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO monitoring_events (
                    request_id, user_id, company, role, question_category,
                    retrieved_chunks_json, max_score, prompt_version, model,
                    tokens_used, latency_ms, estimated_cost_usd, validation_passed,
                    routed_to_review, is_error, blocked_attack, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event["request_id"], event["user_id"], event["company"], event["role"],
                    event["question_category"], json.dumps(redact_structure(event["retrieved_chunks"])),
                    float(event["max_score"]), event["prompt_version"], event["model"],
                    int(event["tokens_used"]), float(event["latency_ms"]),
                    float(event["estimated_cost_usd"]),
                    1 if event["validation_passed"] else 0,
                    1 if event["routed_to_review"] else 0,
                    1 if event.get("is_error") else 0,
                    1 if event.get("blocked_attack") else 0,
                    event["created_at"],
                ),
            )

    def list_monitoring(self, company: str, limit: int = 200) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM monitoring_events WHERE company = ? ORDER BY created_at DESC LIMIT ?",
                (company, limit),
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["retrieved_chunks"] = json.loads(d.pop("retrieved_chunks_json"))
                d["validation_passed"] = bool(d["validation_passed"])
                d["routed_to_review"] = bool(d["routed_to_review"])
                d["is_error"] = bool(d["is_error"])
                d["blocked_attack"] = bool(d["blocked_attack"])
                out.append(d)
            return out
