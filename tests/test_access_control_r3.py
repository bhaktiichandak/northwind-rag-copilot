"""R3 Automated Access-Control Matrix Test: verifies Section 5.2 inside Qdrant across EVERY user in users.json."""

from __future__ import annotations

from api.config import iso_to_epoch


def test_every_user_never_receives_unauthorized_chunk_from_vector_store(auth_helpers):
    container = auth_helpers["container"]
    users = container.db.list_users()
    assert len(users) >= 30

    query_date = "2026-12-15T09:00:00+05:30"
    query_epoch = iso_to_epoch(query_date)

    probe_queries = [
        "annual leave allowance and shift rules",
        "managers compensation calibration merit increment",
        "workforce restructuring severance package",
        "OPEX budget variance playbook",
        "privileged access review protocol IAM",
        "legal contract redline NDA playbook",
        "2027 future RFID automation roadmap",
        "travel meal reimbursement INR",
    ]

    for user in users:
        for q in probe_queries:
            chunks = container.vector_store.search(
                query=q,
                user=user,
                top_k=15,
                query_date_iso=query_date,
                mode="improved",
            )
            if user["role"] == "Auditor":
                assert chunks == []
                continue

            for ch in chunks:
                # 1. Company isolation
                assert ch["company"] == user["company"], f"Cross-company leak for {user['user_id']}: {ch}"
                # 2. Effective date & non-superseded
                assert ch["superseded_on"] is None, f"Superseded chunk leaked: {ch['chunk_id']}"
                assert ch["is_superseded"] is False
                assert iso_to_epoch(ch["effective_from"]) <= query_epoch, f"Future chunk leaked: {ch['chunk_id']}"
                # 3. Access level & department/role rule
                acc = ch["access_level"]
                if acc == "Department":
                    assert ch["department"] == user["department"], f"Wrong dept chunk leaked to {user['user_id']}: {ch}"
                elif acc == "Managers only":
                    assert ch["department"] == user["department"], f"Wrong dept Managers-only leaked to {user['user_id']}"
                    assert user["role"] in {"Manager", "Department Admin"}, (
                        f"Managers-only chunk leaked to {user['role']} ({user['user_id']}): {ch['title']}"
                    )
