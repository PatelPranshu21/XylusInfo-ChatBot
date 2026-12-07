import pytest
from backend.tests.conftest import ADMIN_HEADERS, create_sample_pdf_bytes


def test_missing_information_no_fabrication(client):
    """
    Test 5: Missing information handling
    - Ask a question not covered by the uploaded knowledge base
    - Verify that the chatbot does NOT hallucinate or fabricate facts
    - Verify it returns a clear 'not available in the knowledge base' response
    """
    # 1. Register website
    reg_resp = client.post(
        "/api/websites",
        headers=ADMIN_HEADERS,
        json={"website_name": "ABC College", "domain": "abccollege.edu"},
    )
    website_id = reg_resp.json()["id"]
    public_id = reg_resp.json()["public_website_id"]

    # 2. Upload content strictly about library hours
    pdf_bytes = create_sample_pdf_bytes(
        "Library Rules",
        "The ABC College Library is open Monday to Friday from 8:00 AM to 9:00 PM. Books may be borrowed for up to 14 days.",
    )
    client.post(
        f"/api/ingestion/upload/{website_id}",
        headers=ADMIN_HEADERS,
        files={"file": ("library.pdf", pdf_bytes, "application/pdf")},
    )

    # 3. Create session
    token = client.post("/api/widget/session", json={"public_website_id": public_id}).json()["session_token"]

    # 4. Ask completely unrelated question not present in knowledge base
    unrelated_resp = client.post(
        "/api/chat/message",
        json={
            "message": "What is the secret recipe for deep fried astronaut space pudding and rocket fuel?",
            "session_token": token,
        },
    )
    assert unrelated_resp.status_code == 200
    data = unrelated_resp.json()
    answer = data["answer"]

    # Must politely state that information is not available
    assert "not available" in answer.lower()
    # Must not contain fabricated claims
    assert "space pudding" not in answer.lower()
    assert len(data["sources"]) == 0
