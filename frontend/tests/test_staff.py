"""Support dashboard, ticket management, approvals, knowledge base and admin dashboard."""

from __future__ import annotations

import httpx

from config import Settings
from fake_backend import (
    ADMIN_USER,
    AGENT_USER,
    body,
    click,
    customer,
    fail,
    metrics,
    no_exception,
    ok,
    page,
    refund,
    staff_ticket,
    text,
    view,
)
from views.knowledge_base import upload_problem
from views.ticket_management import matching

MINE = AGENT_USER["user_id"]


def test_support_dashboard_counts(backend):
    backend.on("GET", "/tickets", page([
        staff_ticket("TCK-1", priority="HIGH", assigned_agent_id=MINE),
        staff_ticket("TCK-2", priority="URGENT", status="ESCALATED", assigned_agent_id="other"),
        staff_ticket("TCK-3", priority="URGENT", status="CLOSED", assigned_agent_id=MINE),
    ]))
    backend.on("GET", "/approvals/pending", page([], total=4))
    at = view("agent_dashboard", AGENT_USER)
    no_exception(at)
    assert metrics(at) == {"Assigned to me": "1", "Assigned tickets": "2", "Open tickets": "2",
                           "Escalated": "1", "High priority": "1", "Urgent": "1", "Pending approvals": "4"}


def test_search_and_filters():
    tickets = [
        staff_ticket("TCK-1", subject="Late parcel", priority="HIGH", assigned_agent_id=MINE),
        staff_ticket("TCK-2", subject="Charged twice", description="Card billed two times"),
    ]
    numbers = lambda found: [t["ticket_number"] for t in found]  # noqa: E731
    assert numbers(matching(tickets, search="BILLED card", priority=None, agent_id=None)) == ["TCK-2"]
    assert numbers(matching(tickets, search="", priority="HIGH", agent_id=None)) == ["TCK-1"]
    assert numbers(matching(tickets, search="", priority=None, agent_id=MINE)) == ["TCK-1"]
    assert numbers(matching(tickets, search="tck-2", priority="HIGH", agent_id=None)) == []


def _management(backend):
    found = staff_ticket("TCK-1")
    note = {"type": "INTERNAL_NOTE", "by": "SUPPORT_AGENT", "message": "Called the courier",
            "old_value": None, "new_value": None, "at": "2026-12-01T11:00:00+05:30", "internal": True}
    backend.on("GET", "/tickets", page([found]))
    backend.on("GET", "/tickets/TCK-1", ok({"ticket": found, "history": [note]}))
    backend.on("GET", "/customers/c-1", ok(customer()))
    at = view("ticket_management", AGENT_USER)
    at.selectbox(key="staff_ticket_choice").select("TCK-1").run()
    no_exception(at)
    return at


def test_ticket_detail_and_update_sends_only_changes(backend):
    backend.on("PATCH", "/tickets/TCK-1", ok(staff_ticket("TCK-1")))
    at = _management(backend)
    assert "Called the courier" in text(at) and "Internal note" in text(at)
    assert "The parcel is late" in text(at) and "Test Customer" in text(at)
    assert at.dataframe[0].value["Customer"].tolist() == ["Test Customer"]
    click(at, "Save changes")
    assert "Nothing was changed." in text(at) and not backend.sent("PATCH", "/tickets/TCK-1")
    at.selectbox(key="update_priority_0").select("URGENT")
    at.selectbox(key="update_assign_0").select("me")
    click(at, "Save changes")
    assert body(backend.sent("PATCH", "/tickets/TCK-1")[0]) == {
        "priority": "URGENT", "assigned_agent_id": MINE}
    assert "Ticket TCK-1 was updated." in text(at)


def test_replies_notes_and_escalation(backend):
    backend.on("POST", "/tickets/TCK-1/messages", ok({}, status=201))
    backend.on("POST", "/tickets/TCK-1/escalate", ok({}))
    at = _management(backend)
    at.text_area(key="reply_text_0").input("We are on it")
    click(at, "Send to customer")
    at.text_area(key="note_text_0").input("Refund likely")
    click(at, "Add internal note")
    at.text_area(key="escalate_text_0").input("Third complaint")
    click(at, "Escalate")
    no_exception(at)
    assert [body(r) for r in backend.sent("POST", "/tickets/TCK-1/messages")] == [
        {"body": "We are on it", "internal": False}, {"body": "Refund likely", "internal": True}]
    assert body(backend.sent("POST", "/tickets/TCK-1/escalate")[0]) == {
        "reason": "Third complaint", "priority": "HIGH"}


def test_a_refused_status_change_shows_the_reason(backend):
    backend.on("PATCH", "/tickets/TCK-1", fail(409, "CONFLICT", "A closed ticket cannot be reopened"))
    at = _management(backend)
    at.selectbox(key="update_status_0").select("CLOSED")
    click(at, "Save changes")
    assert "A closed ticket cannot be reopened" in text(at)


def _approval(status="PENDING"):
    return {
        "approval_id": "ap-1", "ticket_number": "TCK-1", "status": status, "priority": "MEDIUM",
        "requires_approval": True, "customer_id": "c-1", "conversation_id": "conv-1",
        "reason": "Refund approval required", "context": {"order_number": "ORD-1"},
        "requested_at": "2026-12-01T10:00:00+05:30", "expires_at": "2026-12-08T10:00:00+05:30",
        "decided_by_id": None, "decided_at": None, "decision_notes": None,
    }


def _approvals(backend):
    backend.on("GET", "/approvals/pending", page([_approval()]))
    backend.on("GET", "/approvals/ap-1", ok(_approval() | {"refunds": [refund(
        evaluation={"review_reasons": [{"code": "HIGH", "message": "Above the limit"}]})]}))
    backend.on("GET", "/customers/c-1", ok(customer()))
    backend.on("GET", "/refunds", page([]))
    at = view("approvals", AGENT_USER)
    at.selectbox(key="approval_choice").select("ap-1").run()
    no_exception(at)
    return at


def test_a_decision_needs_a_reason_and_a_confirmation(backend):
    backend.on("POST", "/approvals/ap-1/approve", ok(
        {"approval": _approval("APPROVED") | {"decided_at": "2026-12-02T10:00:00+05:30"},
         "workflow": {"resumed": True, "status": "review_completed", "conversation_id": "conv-1",
                      "customer_message": "Your refund was approved."}}, "Approved"))
    at = _approvals(backend)
    assert "Above the limit" in text(at)
    assert any("INR 1,499.00" in str(d.value.get("Requested amount")) for d in at.dataframe
               if "Requested amount" in d.value)
    click(at, "Approve")
    assert "Enter the reason" in text(at)
    at.text_area(key="reason_ap-1").input("Photos checked")
    click(at, "Approve")
    assert "You are about to approve ticket TCK-1 (INR 1,499.00)" in text(at)
    assert not backend.sent("POST", "/approvals/ap-1/approve")  # nothing sent yet
    click(at, "Cancel")
    assert "You are about to" not in text(at)
    click(at, "Approve")
    click(at, "Yes, approve")
    no_exception(at)
    (sent,) = backend.sent("POST", "/approvals/ap-1/approve")
    assert body(sent) == {"reason": "Photos checked"}
    assert "Approved: ticket TCK-1. The customer's conversation was resumed." in text(at)


def test_an_already_decided_request_is_not_shown_as_success(backend):
    backend.on("POST", "/approvals/ap-1/reject",
               fail(409, "CONFLICT", "This request has already been decided"))
    at = _approvals(backend)
    at.text_area(key="reason_ap-1").input("No")
    click(at, "Reject")
    click(at, "Yes, reject")
    assert "Not recorded: This request has already been decided" in text(at)
    assert not at.success and "approval_decisions" not in at.session_state


def test_nothing_pending(backend):
    backend.on("GET", "/approvals/pending", page([]))
    backend.on("GET", "/refunds", page([refund(status="REJECTED", decided_at="2026-12-02T10:00:00+05:30",
                                              decision_notes="Used item")]))
    at = view("approvals", ADMIN_USER)
    assert "Nothing is waiting for a decision." in text(at)
    assert at.dataframe[0].value["Reason given"].tolist() == ["Used item"]


def _document(**extra):
    return {"document_id": "d-1", "document_name": "Returns policy", "original_filename": "returns.pdf",
            "file_type": "pdf", "status": "COMPLETED", "visibility": "PUBLIC", "category": "policy",
            "version": 1, "is_current": True, "chunk_count": 3, "error": None, "uploaded_by": "u",
            "created_at": "2026-12-01T10:00:00+05:30"} | extra


def test_upload_checks_before_sending():
    settings = Settings(upload_types=("pdf", "md"), max_upload_mb=1)
    assert upload_problem("a.PDF", 10, settings) is None
    assert upload_problem("a.markdown", 10, settings) is None
    assert "Allowed file types" in upload_problem("a.exe", 10, settings)
    assert "empty" in upload_problem("a.pdf", 0, settings)
    assert "larger than 1 MB" in upload_problem("a.pdf", 2 * 1024 * 1024, settings)


def test_an_administrator_uploads_a_document(backend):
    backend.on("GET", "/knowledge-base/documents", page([_document()]))
    backend.on("POST", "/knowledge-base/documents", ok(
        {"document_id": "d-2", "document_name": "faq.txt", "status": "COMPLETED", "duplicate": False,
         "version": 1, "visibility": "INTERNAL", "chunk_count": 2, "error": None},
        "Document ingested", 201))
    at = view("knowledge_base", ADMIN_USER)
    assert [t.label for t in at.tabs] == ["Documents", "Search", "Upload"]
    click(at, "Upload")
    assert "Choose a file to upload." in text(at)
    at.file_uploader(key="kb_file_0").set_value(("faq.txt", b"Questions", "text/plain"))
    click(at, "Upload")
    no_exception(at)
    (sent,) = backend.sent("POST", "/knowledge-base/documents")
    assert b'filename="faq.txt"' in sent.content and b"INTERNAL" in sent.content
    assert "Document ingested: faq.txt (2 passages, completed)." in text(at)


def test_a_failed_ingestion_is_reported(backend):
    backend.on("GET", "/knowledge-base/documents", page([]))
    backend.on("POST", "/knowledge-base/documents",
               fail(502, "INGESTION_FAILED", "The AI service is not configured on the server"))
    at = view("knowledge_base", ADMIN_USER)
    at.file_uploader(key="kb_file_0").set_value(("faq.txt", b"Questions", "text/plain"))
    click(at, "Upload")
    assert "not configured on the server" in text(at) and not at.success


def test_deleting_needs_confirmation_and_agents_cannot_change_documents(backend):
    backend.on("GET", "/knowledge-base/documents", page([_document()]))
    backend.on("DELETE", "/knowledge-base/documents/d-1", ok(None, "Document deleted"))
    agent = view("knowledge_base", AGENT_USER)
    agent.selectbox(key="kb_choice").select("d-1").run()
    assert [t.label for t in agent.tabs] == ["Documents", "Search"]
    assert "Delete document" not in [b.label for b in agent.button]

    at = view("knowledge_base", ADMIN_USER)
    at.selectbox(key="kb_choice").select("d-1").run()
    click(at, "Delete document")
    assert not backend.sent("DELETE", "/knowledge-base/documents/d-1")
    click(at, "Yes, delete")
    no_exception(at)
    assert len(backend.sent("DELETE", "/knowledge-base/documents/d-1")) == 1
    assert "Returns policy was deleted." in text(at)


def test_searching_the_knowledge_base(backend):
    backend.on("GET", "/knowledge-base/documents", page([]))
    backend.on("POST", "/knowledge-base/search", ok({"results": [{
        "document_id": "d-1", "document_name": "Returns", "source": "Returns, page 1",
        "content": "Returns are accepted within 10 days", "similarity": 0.81}]}))
    at = view("knowledge_base", AGENT_USER)
    at.text_input(key="kb_query").input("return window")
    click(at, "Search")
    assert "Returns are accepted within 10 days" in text(at)
    assert body(backend.sent("POST", "/knowledge-base/search")[0]) == {
        "query": "return window", "include_internal": False, "category": None}
    backend.on("POST", "/knowledge-base/search", fail(503, "SERVICE_UNAVAILABLE", "Search is unavailable"))
    click(at, "Search")
    assert "Search is unavailable" in text(at) and "within 10 days" not in text(at)


def test_admin_dashboard_shows_only_real_figures(backend):
    totals = {None: 10, "RESOLVED": 3, "CLOSED": 2}
    backend.on("GET", "/tickets", lambda r: page([staff_ticket()], total=totals[r.url.params.get("status")]))
    backend.on("GET", "/refunds", page([], total=1))
    backend.on("GET", "/approvals/pending", page([], total=6))
    backend.on("GET", "/knowledge-base/documents", page([], total=7))
    backend.on("GET", "/health", httpx.Response(200, json={
        "status": "degraded", "checks": {"database": "ok", "ai_service": "not_configured"}}))
    at = view("admin_dashboard", ADMIN_USER)
    no_exception(at)
    assert metrics(at) == {"Support tickets": "10", "Open tickets": "5", "Resolved tickets": "5",
                           "Pending refunds": "2", "Pending approvals": "6", "Knowledge documents": "7"}
    assert "Total customers" not in metrics(at) and "has no endpoint" in text(at)
    assert "not configured" in text(at)
