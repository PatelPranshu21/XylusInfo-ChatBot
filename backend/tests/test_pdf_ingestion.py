import uuid
import pytest
from backend.config import settings
from backend.tests.conftest import ADMIN_HEADERS, create_sample_pdf_bytes


def test_pdf_chatbot_ingestion_and_qa(client):
    """
    Test 1: PDF-based chatbot
    - Register ABC College
    - Upload PDF with admissions and course data
    - Query chatbot about admissions and courses
    - Verify answers and source references
    """
    # 1. Register ABC College
    reg_resp = client.post(
        "/api/websites",
        headers=ADMIN_HEADERS,
        json={
            "website_name": "ABC College",
            "domain": "abccollege.edu",
            "widget_title": "ABC College Assistant",
            "welcome_message": "Welcome to ABC College admissions!",
        },
    )
    assert reg_resp.status_code == 201, reg_resp.text
    website_data = reg_resp.json()
    website_id = website_data["id"]
    public_id = website_data["public_website_id"]

    # 2. Upload PDF
    pdf_text = "ABC College offers undergraduate courses: BTech Computer Science, BCA, and postgraduate MBA. The tuition fee for BTech is $8,000 per semester. Admissions for Fall 2026 open on June 1st. Average placement salary is $85,000."
    pdf_bytes = create_sample_pdf_bytes("ABC College Prospectus", pdf_text)

    files = {
        "file": ("abc_prospectus.pdf", pdf_bytes, "application/pdf")
    }
    upload_resp = client.post(
        f"/api/ingestion/upload/{website_id}",
        headers=ADMIN_HEADERS,
        files=files,
    )
    assert upload_resp.status_code == 201, upload_resp.text
    source_data = upload_resp.json()
    assert source_data["status"] == "completed"
    assert source_data["total_chunks"] > 0

    # 3. Initialize widget session
    sess_resp = client.post(
        "/api/widget/session",
        json={"public_website_id": public_id},
    )
    assert sess_resp.status_code == 200
    session_token = sess_resp.json()["session_token"]

    # 4. Ask about courses
    chat_resp = client.post(
        "/api/chat/message",
        json={
            "message": "What courses does ABC College offer?",
            "session_token": session_token,
        },
    )
    assert chat_resp.status_code == 200, chat_resp.text
    ans_data = chat_resp.json()
    assert len(ans_data["answer"]) > 10
    assert any(term in ans_data["answer"] for term in ("BTech", "BCA", "MBA", "courses"))
    assert len(ans_data["sources"]) > 0
    assert ans_data["sources"][0]["document_name"] == "abc_prospectus.pdf"
