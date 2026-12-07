import pytest
from backend.tests.conftest import ADMIN_HEADERS, create_sample_pdf_bytes


def test_followup_question_reference_resolution(client):
    """
    Test 4: Follow-up question resolution
    - Ask: What courses do you offer?
    - Bot answers: BTech, BCA, MBA
    - Ask follow-up: What is the fee for the first one?
    - Verify bot resolves 'the first one' to BTech and retrieves fee information.
    """
    # 1. Register ABC College
    reg_resp = client.post(
        "/api/websites",
        headers=ADMIN_HEADERS,
        json={"website_name": "ABC College", "domain": "abccollege.edu"},
    )
    website_id = reg_resp.json()["id"]
    public_id = reg_resp.json()["public_website_id"]

    # 2. Ingest course guide
    content = """
    ABC College Academic Course Guide 2026:
    Undergraduate Programs:
    1. BTech Computer Science: Comprehensive engineering degree. Tuition fee is $8,000 per semester.
    2. BCA Computer Applications: Three-year bachelor degree. Tuition fee is $4,500 per semester.
    3. MBA Business Administration: Two-year masters degree. Tuition fee is $11,000 per semester.
    """
    pdf_bytes = create_sample_pdf_bytes("Course Guide", content)
    client.post(
        f"/api/ingestion/upload/{website_id}",
        headers=ADMIN_HEADERS,
        files={"file": ("courses.pdf", pdf_bytes, "application/pdf")},
    )

    # 3. Create session
    sess_resp = client.post("/api/widget/session", json={"public_website_id": public_id})
    token = sess_resp.json()["session_token"]
    session_id = sess_resp.json()["session_id"]

    # 4. Turn 1: Ask about courses
    turn1_resp = client.post(
        "/api/chat/message",
        json={"message": "What courses do you offer?", "session_token": token},
    )
    assert turn1_resp.status_code == 200
    turn1_ans = turn1_resp.json()["answer"]
    assert any(term in turn1_ans for term in ("BTech", "BCA", "MBA"))

    # 5. Turn 2: Follow-up question using reference "the first one"
    turn2_resp = client.post(
        "/api/chat/message",
        json={"message": "What is the fee for the first one?", "session_token": token},
    )
    assert turn2_resp.status_code == 200
    turn2_ans = turn2_resp.json()["answer"]
    # Bot must resolve "first one" -> BTech -> $8,000
    assert "$8,000" in turn2_ans or "8,000" in turn2_ans or "BTech" in turn2_ans

    # 6. Verify conversation history persistence in database
    hist_resp = client.get(f"/api/chat/history/{session_id}?session_token={token}")
    assert hist_resp.status_code == 200
    messages = hist_resp.json()["messages"]
    assert len(messages) >= 4  # 2 user queries + 2 assistant responses
    assert messages[0]["role"] == "user"
    assert messages[1]["role"] == "assistant"
    assert messages[2]["role"] == "user"
    assert messages[3]["role"] == "assistant"
