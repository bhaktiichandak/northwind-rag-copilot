"""Streamlit business demo prototype (R6): pure API client with zero business logic."""

from __future__ import annotations

import os

import httpx
import streamlit as st

API_URL = os.environ.get("API_BASE_URL", "http://localhost:8000/api/v1").rstrip("/")

st.set_page_config(page_title="Northwind Copilot (Demo Prototype)", page_icon="🧭", layout="wide")
st.title("Northwind Group — Enterprise RAG Copilot (Streamlit Prototype)")
st.caption("All authentication, RBAC, retrieval, LangGraph, and telemetry run strictly in the FastAPI backend.")


def api_headers() -> dict[str, str]:
    token = st.session_state.get("token")
    return {"Authorization": f"Bearer {token}"} if token else {}


@st.cache_data(ttl=30)
def fetch_demo_users() -> list[dict]:
    r = httpx.get(f"{API_URL}/auth/demo-users", timeout=10.0)
    r.raise_for_status()
    return r.json()["users"]


# Sidebar Sign-in
with st.sidebar:
    st.header("Demo Sign-In")
    try:
        users = fetch_demo_users()
    except Exception as exc:
        st.error(f"Cannot reach API at {API_URL}: {exc}")
        st.stop()

    labels = [f"{u['company']} | {u['role']} | {u['department']} — {u['name']} ({u['user_id']})" for u in users]
    selected_idx = st.selectbox("Choose synthetic user", range(len(users)), format_func=lambda i: labels[i])
    if st.button("Sign In", type="primary", use_container_width=True):
        chosen = users[selected_idx]
        resp = httpx.post(f"{API_URL}/auth/login", json={"user_id": chosen["user_id"]}, timeout=10.0)
        if resp.status_code == 200:
            data = resp.json()
            st.session_state["token"] = data["access_token"]
            st.session_state["user"] = data["user"]
            st.session_state["messages"] = []
            st.success(f"Signed in as {data['user']['name']}")
        else:
            st.error(resp.text)

    if "user" in st.session_state:
        u = st.session_state["user"]
        st.divider()
        st.markdown(f"**User:** {u['name']} (`{u['user_id']}`)")
        st.markdown(f"**Company:** {u['company']}")
        st.markdown(f"**Department:** {u['department']}")
        st.markdown(f"**Role:** `{u['role']}`")

if "token" not in st.session_state:
    st.info("Select a demo user in the sidebar and click **Sign In** to begin.")
    st.stop()

user = st.session_state["user"]
tab_chat, tab_docs, tab_reviews, tab_mon = st.tabs(["Chat", "Documents", "Review Queue", "Monitoring & Audit"])

with tab_chat:
    for idx, msg in enumerate(st.session_state.get("messages", [])):
        with st.chat_message(msg["role"]):
            st.markdown(msg["content"])
            if msg["role"] == "assistant":
                st.caption(f"Status: `{msg['status']}` | Request ID: `{msg['request_id']}` | Prompt: `{msg['prompt_version']}` | Model: `{msg['model']}`")
                if msg.get("citations"):
                    with st.expander(f"Citations ({len(msg['citations'])})"):
                        for c in msg["citations"]:
                            st.markdown(f"- **{c['title']}** | Section: `{c['section']}` | Version: `{c['version']}` (score `{c['score']}`)")
                            st.caption(c.get("excerpt", ""))
                col1, col2, col3 = st.columns([1, 1, 3])
                with col1:
                    if st.button("👍 Helpful", key=f"up_{idx}"):
                        r = httpx.post(
                            f"{API_URL}/feedback",
                            headers=api_headers(),
                            json={"request_id": msg["request_id"], "rating": "helpful"},
                            timeout=10.0,
                        )
                        st.toast("Feedback recorded" if r.status_code == 200 else r.text)
                with col2:
                    if st.button("👎 Not Helpful", key=f"dn_{idx}"):
                        st.session_state[f"show_fb_{idx}"] = True
                if st.session_state.get(f"show_fb_{idx}"):
                    comment = st.text_input("Optional follow-up comment", key=f"cmt_{idx}")
                    if st.button("Submit Negative Feedback", key=f"sub_dn_{idx}"):
                        r = httpx.post(
                            f"{API_URL}/feedback",
                            headers=api_headers(),
                            json={"request_id": msg["request_id"], "rating": "not_helpful", "comment": comment},
                            timeout=10.0,
                        )
                        st.success("Negative feedback logged for follow-up.") if r.status_code == 200 else st.error(r.text)

    if prompt := st.chat_input("Ask a Northwind policy or procedure question..."):
        st.session_state.setdefault("messages", []).append({"role": "user", "content": prompt})
        with st.spinner("Querying backend LangGraph workflow..."):
            r = httpx.post(f"{API_URL}/chat", headers=api_headers(), json={"question": prompt}, timeout=30.0)
        if r.status_code == 200:
            res = r.json()
            st.session_state["messages"].append({
                "role": "assistant",
                "content": res["answer"],
                "status": res["status"],
                "request_id": res["request_id"],
                "citations": res.get("citations", []),
                "prompt_version": res["prompt_version"],
                "model": res["model"],
            })
            st.rerun()
        else:
            st.error(f"API Error {r.status_code}: {r.text}")

with tab_docs:
    st.subheader("Visible Documents")
    r_docs = httpx.get(f"{API_URL}/documents", headers=api_headers(), timeout=10.0)
    if r_docs.status_code == 200:
        docs = r_docs.json()["documents"]
        st.write(f"Showing {len(docs)} documents accessible to your role/department.")
        st.dataframe(docs[:50], use_container_width=True)
    else:
        st.error(r_docs.text)

    if user["role"] == "Department Admin":
        st.divider()
        st.subheader("Upload New Document (Department Admin)")
        with st.form("upload_form"):
            title = st.text_input("Document Title")
            dept = st.selectbox("Department", [user["department"]])
            access = st.selectbox("Access Level", ["All staff", "Department", "Managers only"])
            version = st.text_input("Version", value="v1")
            uploaded = st.file_uploader("File (PDF, DOCX, MD, HTML)", type=["pdf", "docx", "md", "html"])
            if st.form_submit_button("Upload & Index") and uploaded and title:
                files = {"file": (uploaded.name, uploaded.getvalue())}
                data = {"title": title, "department": dept, "access_level": access, "version": version}
                up_r = httpx.post(f"{API_URL}/documents", headers=api_headers(), data=data, files=files, timeout=30.0)
                if up_r.status_code == 200:
                    st.success(up_r.json()["message"])
                    st.rerun()
                else:
                    st.error(up_r.text)

with tab_reviews:
    st.subheader("Human Review Queue")
    r_rev = httpx.get(f"{API_URL}/reviews", headers=api_headers(), timeout=10.0)
    if r_rev.status_code == 200:
        reviews = r_rev.json()["reviews"]
        if not reviews:
            st.info("No review items found.")
        for rev in reviews:
            with st.expander(f"[{rev['decision']}] {rev['review_id']} — {rev['question'][:80]}"):
                st.write(f"**Reason:** {rev['reason']}")
                st.write(f"**Draft Answer:** {rev['draft_answer']}")
                if rev["decision"] == "Pending" and user["role"] == "Reviewer":
                    edited = st.text_area("Edited Answer (if editing)", value=rev["draft_answer"], key=f"ed_{rev['review_id']}")
                    c1, c2, c3 = st.columns(3)
                    if c1.button("Approve", key=f"app_{rev['review_id']}"):
                        httpx.post(f"{API_URL}/reviews/{rev['review_id']}", headers=api_headers(), json={"decision": "Approved"}, timeout=10.0)
                        st.rerun()
                    if c2.button("Save Edited", key=f"sv_{rev['review_id']}"):
                        httpx.post(f"{API_URL}/reviews/{rev['review_id']}", headers=api_headers(), json={"decision": "Edited", "edited_answer": edited}, timeout=10.0)
                        st.rerun()
                    if c3.button("Reject", key=f"rej_{rev['review_id']}"):
                        httpx.post(f"{API_URL}/reviews/{rev['review_id']}", headers=api_headers(), json={"decision": "Rejected"}, timeout=10.0)
                        st.rerun()
    else:
        st.info("Review queue is restricted to Reviewers and Auditors.")

with tab_mon:
    st.subheader("Monitoring & Audit")
    r_mon = httpx.get(f"{API_URL}/monitoring", headers=api_headers(), timeout=10.0)
    if r_mon.status_code == 200:
        m = r_mon.json()
        cols = st.columns(4)
        cols[0].metric("Request Volume", m["request_volume"])
        cols[1].metric("P95 Latency (ms)", m["p95_latency_ms"])
        cols[2].metric("Avg Cost ($)", f"${m['avg_cost_per_answer_usd']:.6f}")
        cols[3].metric("Blocked Attacks", m["blocked_attacks"])
        cols2 = st.columns(4)
        cols2[0].metric("Error Rate", f"{m['error_rate']*100:.1f}%")
        cols2[1].metric("Low-Conf Retrievals", m["low_confidence_retrievals"])
        cols2[2].metric("Review Queue", m["review_queue_size"])
        cols2[3].metric("Helpful Ratio", f"{m['feedback_helpful_ratio']*100:.1f}%")
        if m["negative_feedback_followups"]:
            st.warning("Negative Feedback Follow-ups")
            st.dataframe(m["negative_feedback_followups"], use_container_width=True)
    else:
        st.info("Monitoring view is restricted to Auditors, Reviewers, and Department Admins.")
