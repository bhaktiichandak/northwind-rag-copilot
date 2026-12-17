"""Qdrant vector store wrapper with strict Section 5.2 tenant/role/effective-date filtering inside the vector query."""

from __future__ import annotations

import math
import uuid
from typing import Any

from qdrant_client import QdrantClient, models

from api.config import Settings, iso_to_epoch, now_ist_iso
from api.services.llm_provider import EMBED_DIM, LLMProvider, tokenize


class VectorStore:
    """Manages chunk indexing, deletion, health checks, and RBAC-filtered vector search."""

    def __init__(self, settings: Settings, llm_provider: LLMProvider) -> None:
        self.settings = settings
        self.llm = llm_provider
        self.collection = settings.qdrant_collection
        if settings.qdrant_in_memory:
            self.client = QdrantClient(location=":memory:")
        else:
            self.client = QdrantClient(
                url=settings.qdrant_url,
                api_key=settings.qdrant_api_key or None,
                timeout=5.0,
            )

    def ensure_collection(self) -> None:
        """Create Qdrant collection and payload indexes if missing."""
        collections = [c.name for c in self.client.get_collections().collections]
        if self.collection not in collections:
            self.client.create_collection(
                collection_name=self.collection,
                vectors_config=models.VectorParams(size=EMBED_DIM, distance=models.Distance.COSINE),
            )
            for field, schema in [
                ("company", models.PayloadSchemaType.KEYWORD),
                ("department", models.PayloadSchemaType.KEYWORD),
                ("access_level", models.PayloadSchemaType.KEYWORD),
                ("doc_id", models.PayloadSchemaType.KEYWORD),
                ("is_superseded", models.PayloadSchemaType.BOOL),
                ("effective_from_ts", models.PayloadSchemaType.FLOAT),
            ]:
                try:
                    self.client.create_payload_index(
                        collection_name=self.collection,
                        field_name=field,
                        field_schema=schema,
                    )
                except Exception:
                    # In-memory Qdrant does not need/use payload index DDL
                    pass

    def check_health(self) -> tuple[bool, str]:
        """Verify Qdrant is reachable."""
        try:
            self.client.get_collections()
            return True, "qdrant_ok"
        except Exception as exc:
            return False, f"qdrant_unreachable: {exc}"

    @staticmethod
    def build_access_filter(user: dict[str, Any], query_date_epoch: float) -> models.Filter:
        """Build Section 5.2 access rule filter executed directly inside Qdrant."""
        role = user["role"]
        dept = user["department"]
        company = user["company"]

        access_should: list[models.Condition] = [
            models.FieldCondition(key="access_level", match=models.MatchValue(value="All staff")),
            models.Filter(
                must=[
                    models.FieldCondition(key="access_level", match=models.MatchValue(value="Department")),
                    models.FieldCondition(key="department", match=models.MatchValue(value=dept)),
                ]
            ),
        ]
        if role in {"Manager", "Department Admin"}:
            access_should.append(
                models.Filter(
                    must=[
                        models.FieldCondition(key="access_level", match=models.MatchValue(value="Managers only")),
                        models.FieldCondition(key="department", match=models.MatchValue(value=dept)),
                    ]
                )
            )

        return models.Filter(
            must=[
                models.FieldCondition(key="company", match=models.MatchValue(value=company)),
                models.FieldCondition(key="is_superseded", match=models.MatchValue(value=False)),
                models.FieldCondition(key="effective_from_ts", range=models.Range(lte=query_date_epoch)),
                models.Filter(should=access_should),
            ]
        )

    def upsert_chunks(self, chunks: list[dict[str, Any]]) -> int:
        """Embed and upsert chunks with full Section 5.4 metadata."""
        if not chunks:
            return 0
        self.ensure_collection()
        vectors = self.llm.embed_texts([c["text"] for c in chunks])
        points: list[models.PointStruct] = []
        for ch, vec in zip(chunks, vectors):
            point_uuid = str(uuid.uuid5(uuid.NAMESPACE_DNS, ch["chunk_id"]))
            payload = {
                "chunk_id": ch["chunk_id"],
                "doc_id": ch["doc_id"],
                "company": ch["company"],
                "department": ch["department"],
                "access_level": ch["access_level"],
                "title": ch["title"],
                "section": ch["section"],
                "version": ch["version"],
                "effective_from": ch["effective_from"],
                "effective_from_ts": iso_to_epoch(ch["effective_from"]),
                "superseded_on": ch.get("superseded_on"),
                "is_superseded": ch.get("superseded_on") is not None,
                "format": ch["format"],
                "position": ch["position"],
                "content_hash": ch["content_hash"],
                "text": ch["text"],
            }
            points.append(models.PointStruct(id=point_uuid, vector=vec, payload=payload))

        self.client.upsert(collection_name=self.collection, points=points, wait=True)
        return len(points)

    def delete_document_chunks(self, doc_id: str) -> int:
        """Delete all points belonging to doc_id from Qdrant and return deleted count."""
        self.ensure_collection()
        flt = models.Filter(must=[models.FieldCondition(key="doc_id", match=models.MatchValue(value=doc_id))])
        count_res = self.client.count(collection_name=self.collection, count_filter=flt, exact=True)
        existing = int(count_res.count)
        if existing > 0:
            self.client.delete(
                collection_name=self.collection,
                points_selector=models.FilterSelector(filter=flt),
                wait=True,
            )
        return existing

    def search(
        self,
        *,
        query: str,
        user: dict[str, Any],
        top_k: int | None = None,
        query_date_iso: str | None = None,
        mode: str | None = None,
    ) -> list[dict[str, Any]]:
        """Execute tenant-, role-, and effective-date-filtered search inside Qdrant."""
        if user.get("role") == "Auditor":
            return []

        self.ensure_collection()
        k = top_k or self.settings.retrieval_top_k
        eff_mode = (mode or self.settings.retrieval_mode).lower()
        q_date = query_date_iso or now_ist_iso()
        q_epoch = iso_to_epoch(q_date)

        q_filter = self.build_access_filter(user, q_epoch)
        q_vec = self.llm.embed_texts([query])[0]

        fetch_limit = k if eff_mode == "baseline" else max(k * 5, 25)
        res = self.client.query_points(
            collection_name=self.collection,
            query=q_vec,
            query_filter=q_filter,
            limit=fetch_limit,
            with_payload=True,
        )
        raw_hits: list[dict[str, Any]] = []
        for pt in res.points:
            payload = dict(pt.payload or {})
            payload["dense_score"] = float(pt.score or 0.0)
            payload["score"] = float(pt.score or 0.0)
            raw_hits.append(payload)

        if eff_mode == "baseline" or not raw_hits:
            return raw_hits[:k]

        # Improved mode: combine Qdrant dense cosine score with BM25-like lexical & title matching over permitted candidates
        q_tokens = set(tokenize(query)) - {"northwind", "retail", "logistic", "policy", "guide"}
        if not q_tokens:
            q_tokens = set(tokenize(query))

        reranked: list[dict[str, Any]] = []
        for item in raw_hits:
            doc_tokens = set(tokenize(item.get("text", "")))
            title_tokens = set(tokenize(item.get("title", "")))
            lex_overlap = len(q_tokens & doc_tokens) / max(1, math.sqrt(len(q_tokens)))
            title_overlap = len(q_tokens & title_tokens) / max(1, math.sqrt(len(q_tokens)))
            # Bounded hybrid score in [0, 1]
            dense = max(0.0, float(item["dense_score"]))
            hybrid = min(1.0, 0.45 * dense + 0.38 * min(1.0, lex_overlap * 0.55) + 0.17 * min(1.0, title_overlap * 0.65))
            enriched = dict(item)
            enriched["score"] = round(hybrid, 4)
            reranked.append(enriched)

        reranked.sort(key=lambda x: x["score"], reverse=True)
        return reranked[:k]
