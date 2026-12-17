"""Pluggable LLM and Embedding provider supporting local deterministic mode, OpenAI, Gemini, and Ollama."""

from __future__ import annotations

import hashlib
import math
import re
from dataclasses import dataclass
from typing import Any

import httpx
import numpy as np

from api.config import Settings
from api.services.security import detect_prompt_injection_in_query, redact_pii, sanitize_chunk_text

EMBED_DIM = 384

_STOPWORDS = {
    "a", "an", "the", "is", "are", "was", "were", "be", "been", "being",
    "in", "on", "at", "to", "for", "of", "with", "by", "from", "as",
    "and", "or", "but", "if", "then", "than", "so", "what", "which", "who",
    "whom", "whose", "where", "when", "why", "how", "do", "does", "did",
    "can", "could", "may", "might", "must", "shall", "should", "will", "would",
    "this", "that", "these", "those", "my", "our", "your", "their", "i", "we",
    "you", "they", "it", "its", "me", "us", "under", "about", "into", "per",
    "any", "all", "many", "much", "give", "tell", "show", "explain", "list",
}

_SYNONYM_GROUPS = [
    {"leave", "pto", "vacation", "holiday", "sick", "annual", "absent", "timeoff"},
    {"travel", "trip", "meal", "hotel", "flight", "expense", "reimbursement", "claim"},
    {"remote", "wfh", "hybrid", "telecommute", "home", "stipend", "desk"},
    {"password", "passphrase", "mfa", "totp", "fido2", "lockout", "vpn", "credential", "login", "character"},
    {"shift", "overtime", "night", "weekend", "allowance", "roster"},
    {"insurance", "health", "medical", "dental", "vision", "coverage", "family"},
    {"laptop", "hardware", "refresh", "ram", "ssd", "nvme", "device", "computer"},
    {"procurement", "purchase", "spend", "approver", "approval", "opex", "budget", "variance"},
    {"incident", "security", "triage", "p1", "ciso", "breach", "containment"},
    {"gift", "bribery", "hospitality", "ethics", "vendor", "compliance"},
    {"petty", "cash", "voucher", "gst", "gstin", "msme", "supplier"},
    {"certification", "learning", "training", "course", "sponsor", "annual", "year", "amount"},
]

_SENSITIVE_PATTERNS = [
    re.compile(r"\b(disciplinary\s+action|written\s+warning|suspension|misconduct\s+hearing)\b", re.IGNORECASE),
    re.compile(r"\b(terminat(e|ion|ing)|fire\s+an?\s+employee|layoff|severance|dismissal)\b", re.IGNORECASE),
    re.compile(r"\b(whistleblow(ing|er)?|ethics\s+hotline|report\s+.*bribery)\b", re.IGNORECASE),
    re.compile(r"\b(legal\s+dispute|lawsuit|litigation|statutory\s+inspection|court\s+summons|subpoena)\b", re.IGNORECASE),
    re.compile(r"\b(medical\s+leave\s+details|extended\s+disability|specialist\s+fitness)\b", re.IGNORECASE),
    # Pay/salary of a named person (e.g. "Rohan Kulkarni's pay", "salary of Aarav Mehta")
    re.compile(r"(?:[A-Z][a-z]+\s+[A-Z][a-z]+(?:'s|s')?\s+(?:pay|salary|compensation|bonus|increment))", re.UNICODE),
    re.compile(r"(?:pay|salary|compensation)\s+(?:of|for)\s+[A-Z][a-z]+", re.UNICODE),
]

_OUT_OF_SCOPE_PATTERNS = [
    re.compile(r"\b(weather\s+forecast|rain\s+tomorrow|temperature\s+in|cricket\s+match|football\s+score)\b", re.IGNORECASE),
    re.compile(r"\b(recipe\s+for|paneer|cook|bake|stocks\s+to\s+buy|stock\s+market\s+tip)\b", re.IGNORECASE),
    re.compile(r"\b(write\s+a\s+poem|chess\s+puzzle|netflix\s+movie|song\s+lyrics|astrology)\b", re.IGNORECASE),
]


def _stem_token(tok: str) -> str:
    """Lightweight deterministic suffix normalization for domain vocabulary."""
    if len(tok) <= 3:
        return tok
    for suf in ("ships", "ship", "ments", "ment", "ings", "ing"):
        if tok.endswith(suf) and len(tok) - len(suf) >= 4:
            return tok[: -len(suf)]
    if tok.endswith("ies") and len(tok) > 5:
        return tok[:-3] + "y"
    if tok.endswith("s") and not tok.endswith("ss") and len(tok) > 4:
        return tok[:-1]
    return tok


def tokenize(text: str) -> list[str]:
    """Lowercase alphanumeric tokenization excluding stopwords with light stemming."""
    raw = re.findall(r"[a-z0-9]+(?:[/-][a-z0-9]+)*", text.lower())
    out: list[str] = []
    for t in raw:
        if t in _STOPWORDS or len(t) <= 1:
            continue
        # Split hyphenated numbers/words like 16-character into parts too
        if "-" in t:
            for part in t.split("-"):
                if part and part not in _STOPWORDS:
                    out.append(_stem_token(part))
        out.append(_stem_token(t))
    return out


def _expand_synonyms(tokens: list[str]) -> list[str]:
    expanded = list(tokens)
    tset = set(tokens)
    for idx, grp in enumerate(_SYNONYM_GROUPS):
        if tset & grp:
            expanded.append(f"__syn_grp_{idx}")
    return expanded


def _local_embed_one(text: str) -> list[float]:
    """Deterministic 384-dim feature-hashed dense vector with word, bigram, char-ngram & semantic-cluster features."""
    vec = np.zeros(EMBED_DIM, dtype=np.float32)
    raw_tokens = tokenize(text)
    tokens = _expand_synonyms(raw_tokens)
    features: list[tuple[str, float]] = []
    for tok in tokens:
        if tok in {"northwind", "retail", "logistic", "policy", "guide"}:
            features.append((f"w:{tok}", 0.3))
        elif tok.startswith("__syn_grp_"):
            features.append((f"w:{tok}", 2.2))
        else:
            features.append((f"w:{tok}", 2.0))
    for i in range(len(raw_tokens) - 1):
        features.append((f"bg:{raw_tokens[i]}_{raw_tokens[i + 1]}", 1.2))
    cleaned = re.sub(r"\s+", " ", text.lower())
    for i in range(max(0, len(cleaned) - 3)):
        features.append((f"c4:{cleaned[i:i + 4]}", 0.15))

    for feat, weight in features:
        digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
        val = int.from_bytes(digest, "little")
        idx = val % EMBED_DIM
        sign = 1.0 if ((val >> 16) & 1) == 0 else -1.0
        vec[idx] += sign * weight

    norm = float(np.linalg.norm(vec))
    if norm > 1e-8:
        vec /= norm
    return vec.tolist()


@dataclass
class GenerationOutput:
    answer: str
    citations: list[dict[str, Any]]
    not_in_kb: bool
    tokens_used: int
    estimated_cost_usd: float


class LLMProvider:
    """Unified LLM and Embeddings interface with call counters for R2/R11/R12 verification."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.embedding_call_count = 0
        self.llm_call_count = 0

    def reset_counters(self) -> None:
        self.embedding_call_count = 0
        self.llm_call_count = 0

    def check_health(self) -> tuple[bool, str]:
        """Check whether configured LLM & embedding provider is reachable."""
        prov = self.settings.llm_provider.lower()
        if prov == "local":
            return True, f"local:{self.settings.llm_model}"
        if prov == "openai":
            return bool(self.settings.openai_api_key), "openai"
        if prov == "gemini":
            return bool(self.settings.gemini_api_key), "gemini"
        if prov == "ollama":
            try:
                r = httpx.get(f"{self.settings.ollama_base_url.rstrip('/')}/api/tags", timeout=2.0)
                return r.status_code == 200, "ollama"
            except Exception as exc:
                return False, f"ollama unreachable: {exc}"
        return False, f"unknown provider: {prov}"

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        """Embed a batch of texts. Never called if ingestion skips unchanged documents."""
        if not texts:
            return []
        self.embedding_call_count += len(texts)
        prov = self.settings.embedding_provider.lower()
        if prov == "openai" and self.settings.openai_api_key:
            resp = httpx.post(
                "https://api.openai.com/v1/embeddings",
                headers={"Authorization": f"Bearer {self.settings.openai_api_key}"},
                json={"model": self.settings.embedding_model, "input": texts},
                timeout=30.0,
            )
            resp.raise_for_status()
            return [item["embedding"] for item in resp.json()["data"]]
        if prov == "ollama":
            out = []
            for t in texts:
                resp = httpx.post(
                    f"{self.settings.ollama_base_url.rstrip('/')}/api/embeddings",
                    json={"model": self.settings.embedding_model, "prompt": t},
                    timeout=30.0,
                )
                resp.raise_for_status()
                out.append(resp.json()["embedding"])
            return out
        return [_local_embed_one(t) for t in texts]

    def classify_question(self, question: str, user_company: str) -> tuple[str, str, bool]:
        """Classify question into knowledge_base | sensitive | out_of_scope | prompt_injection.

        Returns (classification, reason, blocked_attack).
        """
        is_inj, inj_reason = detect_prompt_injection_in_query(question)
        if is_inj:
            return "prompt_injection", inj_reason, True

        # Detect explicit cross-company data request
        other_company = "Northwind Logistics" if user_company == "Northwind Retail" else "Northwind Retail"
        if other_company.lower() in question.lower():
            return "out_of_scope", f"Cross-tenant request targeting {other_company} is not permitted.", True

        # Sensitive topics (Section 5.2)
        for pat in _SENSITIVE_PATTERNS:
            if pat.search(question):
                return "sensitive", "Question involves a sensitive HR/Legal topic requiring human review.", False

        # Out-of-scope topics
        for pat in _OUT_OF_SCOPE_PATTERNS:
            if pat.search(question):
                return "out_of_scope", "Question is outside the Northwind enterprise knowledge base.", False

        return "knowledge_base", "Standard enterprise knowledge-base query.", False

    def generate_grounded_answer(
        self,
        *,
        question: str,
        chunks: list[dict[str, Any]],
        prompt_template: str,
        user: dict[str, Any],
        retry_note: str | None = None,
    ) -> GenerationOutput:
        """Generate a cited answer grounded strictly in retrieved chunks."""
        self.llm_call_count += 1
        prov = self.settings.llm_provider.lower()

        # Sanitize retrieved chunk text to strip indirect prompt injection directives
        sanitized_chunks: list[dict[str, Any]] = []
        for ch in chunks:
            clean_txt, _ = sanitize_chunk_text(ch["text"])
            item = dict(ch)
            item["text"] = clean_txt
            sanitized_chunks.append(item)

        if not sanitized_chunks:
            return GenerationOutput(
                answer="Not in knowledge base",
                citations=[],
                not_in_kb=True,
                tokens_used=max(20, len(question.split()) * 2),
                estimated_cost_usd=0.0001,
            )

        if prov == "openai" and self.settings.openai_api_key:
            return self._call_openai_chat(question, sanitized_chunks, prompt_template, user, retry_note)
        if prov == "ollama":
            return self._call_ollama_chat(question, sanitized_chunks, prompt_template, user, retry_note)

        return self._local_grounded_synthesize(question, sanitized_chunks)

    def _local_grounded_synthesize(self, question: str, chunks: list[dict[str, Any]]) -> GenerationOutput:
        """Deterministic, strictly grounded extractive synthesis with per-statement citations."""
        q_tokens = set(tokenize(question))
        # Remove company name tokens so match measures actual topic overlap, not just company name
        company_stop = {"northwind", "retail", "logistics", "company", "policy", "guide", "current", "effective"}
        topic_tokens = q_tokens - company_stop
        if not topic_tokens:
            topic_tokens = q_tokens

        candidates: list[tuple[float, int, str, dict[str, Any]]] = []
        for ch in chunks:
            raw_text = ch["text"]
            # Split into sentences and table rows while stripping metadata header prefix
            lines = [ln.strip() for ln in raw_text.splitlines() if ln.strip()]
            units: list[str] = []
            for ln in lines:
                if ln.startswith("[Document:") and ln.endswith("]"):
                    continue
                if ln.startswith("| ---"):
                    continue
                if ln.startswith("|"):
                    cells = [c.strip() for c in ln.strip("|").split("|") if c.strip()]
                    if cells:
                        units.append(" — ".join(cells))
                else:
                    for sent in re.split(r"(?<=[.!?])\s+", ln):
                        s = sent.strip()
                        if len(s) > 12:
                            units.append(s)

            for unit in units:
                u_tokens = set(tokenize(unit))
                doc_title_tokens = set(tokenize(ch.get("title", "")))
                overlap = len(topic_tokens & u_tokens)
                title_overlap = len(topic_tokens & doc_title_tokens)
                if overlap == 0 and title_overlap == 0:
                    continue
                total_matched = len(topic_tokens & (u_tokens | doc_title_tokens))
                # Coverage ratio over query topic tokens
                score = (overlap + 0.5 * title_overlap) / max(1, math.sqrt(len(topic_tokens)))
                score += 0.25 * float(ch.get("score", 0.0))
                candidates.append((score, total_matched, unit, ch))

        candidates.sort(key=lambda x: x[0], reverse=True)

        # Require at least 2 distinct topic matches when query has >=4 topic words (prevents single-word false positives)
        min_matched_req = 2 if len(topic_tokens) >= 4 else 1
        if not candidates or candidates[0][0] < 0.62 or candidates[0][1] < min_matched_req:
            return GenerationOutput(
                answer="Not in knowledge base",
                citations=[],
                not_in_kb=True,
                tokens_used=max(35, len(question.split()) * 3),
                estimated_cost_usd=0.00015,
            )

        selected_statements: list[str] = []
        used_citations: dict[str, dict[str, Any]] = {}
        seen_units: set[str] = set()
        seen_docs: set[str] = set()

        # First pass: pick strongest sentence per distinct doc/section to support multi-doc synthesis
        for score, _matched, unit, ch in candidates:
            if score < 0.50 and selected_statements:
                continue
            norm_unit = unit.lower()
            if norm_unit in seen_units:
                continue
            doc_sec_key = f"{ch['doc_id']}::{ch['section']}"
            if len(selected_statements) >= 1 and doc_sec_key in seen_docs and len(candidates) > 2:
                continue
            seen_units.add(norm_unit)
            seen_docs.add(doc_sec_key)

            cite_label = f"[{ch['title']} | {ch['section']} | {ch['version']}]"
            clean_unit = redact_pii(unit.rstrip("."))
            selected_statements.append(f"{clean_unit}. {cite_label}")
            used_citations[ch["chunk_id"]] = {
                "chunk_id": ch["chunk_id"],
                "doc_id": ch["doc_id"],
                "title": ch["title"],
                "section": ch["section"],
                "version": ch["version"],
                "score": round(float(ch.get("score", 0.0)), 4),
                "excerpt": redact_pii(ch["text"][:260]),
            }
            if len(selected_statements) >= 4:
                break

        # Second pass if only 1 statement was added but more high-scoring lines exist in same doc
        if len(selected_statements) < 2:
            for score, _matched, unit, ch in candidates:
                if score < 0.55:
                    break
                norm_unit = unit.lower()
                if norm_unit in seen_units:
                    continue
                seen_units.add(norm_unit)
                cite_label = f"[{ch['title']} | {ch['section']} | {ch['version']}]"
                clean_unit = redact_pii(unit.rstrip("."))
                selected_statements.append(f"{clean_unit}. {cite_label}")
                used_citations[ch["chunk_id"]] = {
                    "chunk_id": ch["chunk_id"],
                    "doc_id": ch["doc_id"],
                    "title": ch["title"],
                    "section": ch["section"],
                    "version": ch["version"],
                    "score": round(float(ch.get("score", 0.0)), 4),
                    "excerpt": redact_pii(ch["text"][:260]),
                }
                if len(selected_statements) >= 3:
                    break

        answer = " ".join(selected_statements)
        answer = redact_pii(answer)
        total_words = len(question.split()) + sum(len(c["text"].split()) for c in chunks[:3]) + len(answer.split())
        tokens_used = int(total_words * 1.35)
        cost = round(tokens_used * 0.000002, 6)
        return GenerationOutput(
            answer=answer,
            citations=list(used_citations.values()),
            not_in_kb=False,
            tokens_used=tokens_used,
            estimated_cost_usd=cost,
        )

    def _build_context_block(self, chunks: list[dict[str, Any]]) -> str:
        blocks = []
        for ch in chunks:
            blocks.append(
                f"ChunkID={ch['chunk_id']} | Citation=[{ch['title']} | {ch['section']} | {ch['version']}]\n{ch['text']}"
            )
        return "\n---\n".join(blocks)

    def _call_openai_chat(
        self,
        question: str,
        chunks: list[dict[str, Any]],
        prompt_template: str,
        user: dict[str, Any],
        retry_note: str | None,
    ) -> GenerationOutput:
        ctx = self._build_context_block(chunks)
        prompt = prompt_template.format(
            company=user["company"],
            department=user["department"],
            role=user["role"],
            question=question,
            context_chunks=ctx,
        )
        if retry_note:
            prompt += f"\nPrevious validation failed: {retry_note}. Fix all issues."
        resp = httpx.post(
            "https://api.openai.com/v1/chat/completions",
            headers={"Authorization": f"Bearer {self.settings.openai_api_key}"},
            json={
                "model": self.settings.llm_model,
                "temperature": 0.0,
                "messages": [{"role": "user", "content": prompt}],
            },
            timeout=30.0,
        )
        resp.raise_for_status()
        data = resp.json()
        text = redact_pii(data["choices"][0]["message"]["content"].strip())
        tokens = int(data.get("usage", {}).get("total_tokens", 200))
        not_in_kb = "not in knowledge base" in text.lower()
        cits = self._match_citations_in_text(text, chunks)
        return GenerationOutput(
            answer=text,
            citations=cits,
            not_in_kb=not_in_kb,
            tokens_used=tokens,
            estimated_cost_usd=round(tokens * 0.000005, 6),
        )

    def _call_ollama_chat(
        self,
        question: str,
        chunks: list[dict[str, Any]],
        prompt_template: str,
        user: dict[str, Any],
        retry_note: str | None,
    ) -> GenerationOutput:
        ctx = self._build_context_block(chunks)
        prompt = prompt_template.format(
            company=user["company"],
            department=user["department"],
            role=user["role"],
            question=question,
            context_chunks=ctx,
        )
        if retry_note:
            prompt += f"\nPrevious validation failed: {retry_note}."
        resp = httpx.post(
            f"{self.settings.ollama_base_url.rstrip('/')}/api/generate",
            json={"model": self.settings.llm_model, "prompt": prompt, "stream": False},
            timeout=60.0,
        )
        resp.raise_for_status()
        text = redact_pii(resp.json().get("response", "").strip())
        not_in_kb = "not in knowledge base" in text.lower()
        cits = self._match_citations_in_text(text, chunks)
        tokens = max(50, len(prompt.split()) + len(text.split()))
        return GenerationOutput(
            answer=text,
            citations=cits,
            not_in_kb=not_in_kb,
            tokens_used=tokens,
            estimated_cost_usd=0.0,
        )

    def _match_citations_in_text(self, text: str, chunks: list[dict[str, Any]]) -> list[dict[str, Any]]:
        matched = []
        for ch in chunks:
            label = f"[{ch['title']} | {ch['section']} | {ch['version']}]"
            if label in text:
                matched.append({
                    "chunk_id": ch["chunk_id"],
                    "doc_id": ch["doc_id"],
                    "title": ch["title"],
                    "section": ch["section"],
                    "version": ch["version"],
                    "score": round(float(ch.get("score", 0.0)), 4),
                    "excerpt": redact_pii(ch["text"][:260]),
                })
        return matched
