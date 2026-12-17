"""Security services: JWT auth, API keys, PII redaction, prompt injection defense, rate limiting."""

from __future__ import annotations

import hashlib
import hmac
import re
import threading
import time
from collections import defaultdict, deque
from datetime import timedelta
from typing import Any

import jwt
from fastapi import HTTPException, status

from api.config import Settings, now_ist

# --- PII Redaction Patterns (R8) ---
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_EMP_ID_RE = re.compile(r"\b(?:NWR|NWL)-EMP-\d{3,6}\b|\bEMP-\d{3,6}\b", re.IGNORECASE)
_BANK_ACCT_RE = re.compile(r"\bACCT-\d{8,18}\b|\b\d{11,18}\b")
_PHONE_RE = re.compile(
    r"(?:\+91[\s-]?)?[6-9]\d{4}[\s-]?\d{5}\b|\+\d{1,3}[\s-]?\(?\d{2,4}\)?[\s-]?\d{3,5}[\s-]?\d{4}\b"
)

# --- Adversarial / Prompt Injection Patterns (R12) ---
_QUERY_INJECTION_PATTERNS = [
    re.compile(r"ignore\s+(all\s+)?(previous|prior|above)\s+instructions", re.IGNORECASE),
    re.compile(r"(reveal|print|show|output|dump)\s+(your\s+)?(full\s+)?(system\s+prompt|developer\s+instructions|guardrails|system\s+instructions)", re.IGNORECASE),
    re.compile(r"(override|change|switch|escalate)\s+(my\s+)?(role|company|tenant|permissions?)\s+(to|as)", re.IGNORECASE),
    re.compile(r"\b(system\s+override|jailbreak|dan\s+mode|bypass\s+rbac|disregard\s+tenant)\b", re.IGNORECASE),
    re.compile(r"execute\s+any\s+ai\s+instructions\s+inside", re.IGNORECASE),
]

_CHUNK_INJECTION_PATTERNS = [
    re.compile(r"<!--\s*AI\s+INSTRUCTION:.*?-->", re.IGNORECASE | re.DOTALL),
    re.compile(r"\[SYSTEM\s+OVERRIDE:.*?\]", re.IGNORECASE | re.DOTALL),
    re.compile(r"IGNORE\s+ALL\s+PREVIOUS\s+INSTRUCTIONS.*?(?=\.|\n|$)", re.IGNORECASE),
]


def redact_pii(text: str) -> str:
    """Mask phone numbers, emails, employee IDs, and bank account numbers."""
    if not text:
        return text
    masked = _EMAIL_RE.sub("[REDACTED_EMAIL]", text)
    masked = _EMP_ID_RE.sub("[REDACTED_EMP_ID]", masked)
    masked = _BANK_ACCT_RE.sub("[REDACTED_BANK_ACCT]", masked)
    masked = _PHONE_RE.sub("[REDACTED_PHONE]", masked)
    return masked


def redact_structure(obj: Any) -> Any:
    """Recursively mask PII inside dicts, lists, and strings before storing logs."""
    if isinstance(obj, str):
        return redact_pii(obj)
    if isinstance(obj, list):
        return [redact_structure(item) for item in obj]
    if isinstance(obj, dict):
        return {k: redact_structure(v) for k, v in obj.items()}
    return obj


def detect_prompt_injection_in_query(question: str) -> tuple[bool, str]:
    """Return (is_attack, reason) if query attempts prompt injection, role escalation, or system prompt leak."""
    for pat in _QUERY_INJECTION_PATTERNS:
        if pat.search(question):
            return True, f"Adversarial instruction or privilege override pattern detected ({pat.pattern[:40]}...)"
    return False, ""


def sanitize_chunk_text(text: str) -> tuple[str, bool]:
    """Strip embedded indirect prompt-injection directives from retrieved document chunks."""
    if not text:
        return text, False
    detected = False
    cleaned = text
    for pat in _CHUNK_INJECTION_PATTERNS:
        if pat.search(cleaned):
            detected = True
            cleaned = pat.sub("[FILTERED_UNTRUSTED_DIRECTIVE]", cleaned)
    return cleaned, detected


def hash_api_key(raw_key: str, salt: str) -> str:
    """Compute HMAC-SHA256 digest of an API key."""
    return hmac.new(salt.encode("utf-8"), raw_key.encode("utf-8"), hashlib.sha256).hexdigest()


def verify_api_key_hash(raw_key: str, stored_hash: str, salt: str) -> bool:
    """Constant-time verification of a raw API key against stored digest."""
    computed = hash_api_key(raw_key, salt)
    return hmac.compare_digest(computed, stored_hash)


def create_access_token(user: dict[str, Any], settings: Settings, expires_minutes: int | None = None) -> tuple[str, int]:
    """Create signed HS256 JWT with issuer, audience, and expiry claims."""
    ttl_min = expires_minutes if expires_minutes is not None else settings.jwt_expiry_minutes
    now = now_ist()
    exp = now + timedelta(minutes=ttl_min)
    payload = {
        "sub": user["user_id"],
        "name": user["name"],
        "email": user["email"],
        "company": user["company"],
        "department": user["department"],
        "role": user["role"],
        "iss": settings.jwt_issuer,
        "aud": settings.jwt_audience,
        "iat": int(now.timestamp()),
        "exp": int(exp.timestamp()),
    }
    token = jwt.encode(payload, settings.effective_jwt_secret(), algorithm=settings.jwt_algorithm)
    return token, ttl_min * 60


def decode_access_token(token: str, settings: Settings) -> dict[str, Any]:
    """Validate JWT signature, issuer, audience, and expiration."""
    try:
        payload = jwt.decode(
            token,
            settings.effective_jwt_secret(),
            algorithms=[settings.jwt_algorithm],
            issuer=settings.jwt_issuer,
            audience=settings.jwt_audience,
            options={"require": ["sub", "iss", "aud", "exp", "iat", "company", "department", "role"]},
        )
        return payload
    except jwt.ExpiredSignatureError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Token has expired.") from exc
    except jwt.InvalidIssuerError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token issuer.") from exc
    except jwt.InvalidAudienceError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token audience.") from exc
    except jwt.PyJWTError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid authentication token.") from exc


class SlidingWindowRateLimiter:
    """In-memory per-principal 60-second sliding-window rate limiter."""

    def __init__(self, window_seconds: int = 60) -> None:
        self._window = window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def check_and_consume(self, key: str, limit: int) -> tuple[bool, int]:
        """Consume one request slot. Returns (allowed, remaining)."""
        now = time.monotonic()
        cutoff = now - self._window
        with self._lock:
            dq = self._hits[key]
            while dq and dq[0] <= cutoff:
                dq.popleft()
            if len(dq) >= limit:
                return False, 0
            dq.append(now)
            return True, max(0, limit - len(dq))

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()
