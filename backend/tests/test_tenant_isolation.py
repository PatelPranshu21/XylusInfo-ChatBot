import pytest
from backend.tests.conftest import ADMIN_HEADERS, create_sample_pdf_bytes


def test_strict_multi_website_tenant_isolation(client):
    """
    Test 3: Multi-website isolation
    - Register ABC College and XYZ Store
    - Ingest different documents for each
    - Cross-query ABC College with XYZ Store questions
    - Verify that ABC College NEVER receives XYZ Store information
    - Verify that XYZ Store NEVER receives ABC College information
    """
    # 1. Register ABC College
    abc_resp = client.post(
        "/api/websites",
        headers=ADMIN_HEADERS,
        json={"website_name": "ABC College", "domain": "abccollege.edu"},
    )
    assert abc_resp.status_code == 201
    abc_id = abc_resp.json()["id"]
    abc_pub = abc_resp.json()["public_website_id"]

    # Ingest ABC document
    abc_pdf = create_sample_pdf_bytes(
        "ABC College Handbook",
        "ABC College academic calendar: BTech tuition fee is exactly $8,000. Fall semester commences August 20th.",
    )
    client.post(
        f"/api/ingestion/upload/{abc_id}",
        headers=ADMIN_HEADERS,
        files={"file": ("abc_calendar.pdf", abc_pdf, "application/pdf")},
    )

    # 2. Register XYZ Store
    xyz_resp = client.post(
        "/api/websites",
        headers=ADMIN_HEADERS,
        json={"website_name": "XYZ Store", "domain": "xyzstore.com"},
    )
    assert xyz_resp.status_code == 201
    xyz_id = xyz_resp.json()["id"]
    xyz_pub = xyz_resp.json()["public_website_id"]

    # Ingest XYZ document
    xyz_pdf = create_sample_pdf_bytes(
        "XYZ Store Returns Policy",
        "XYZ Store Return Policy: Customers can get a full refund on electronics within 30 days of purchase with original receipt.",
    )
    client.post(
        f"/api/ingestion/upload/{xyz_id}",
        headers=ADMIN_HEADERS,
        files={"file": ("xyz_returns.pdf", xyz_pdf, "application/pdf")},
    )

    # 3. Create scoped sessions
    abc_token = client.post("/api/widget/session", json={"public_website_id": abc_pub}).json()["session_token"]
    xyz_token = client.post("/api/widget/session", json={"public_website_id": xyz_pub}).json()["session_token"]

    # 4. Ask ABC College about XYZ Store's return policy
    cross_resp_abc = client.post(
        "/api/chat/message",
        json={
            "message": "What is the return policy for electronics and refunds?",
            "session_token": abc_token,
        },
    )
    assert cross_resp_abc.status_code == 200
    abc_answer = cross_resp_abc.json()["answer"]
    # MUST NOT contain XYZ Store facts
    assert "30 days" not in abc_answer
    assert "XYZ Store" not in abc_answer
    assert "not available" in abc_answer.lower()
    assert len(cross_resp_abc.json()["sources"]) == 0

    # 5. Ask XYZ Store about ABC College's tuition fee
    cross_resp_xyz = client.post(
        "/api/chat/message",
        json={
            "message": "What is the tuition fee for BTech courses?",
            "session_token": xyz_token,
        },
    )
    assert cross_resp_xyz.status_code == 200
    xyz_answer = cross_resp_xyz.json()["answer"]
    # MUST NOT contain ABC College facts
    assert "$8,000" not in xyz_answer
    assert "ABC College" not in xyz_answer
    assert "not available" in xyz_answer.lower()
    assert len(cross_resp_xyz.json()["sources"]) == 0

    # 6. Verify valid tenant queries succeed for their respective knowledge bases
    legit_abc = client.post(
        "/api/chat/message",
        json={"message": "What is the tuition fee?", "session_token": abc_token},
    )
    assert legit_abc.status_code == 200
    assert "$8,000" in legit_abc.json()["answer"] or "8,000" in legit_abc.json()["answer"]

    legit_xyz = client.post(
        "/api/chat/message",
        json={"message": "What is the return policy for electronics?", "session_token": xyz_token},
    )
    assert legit_xyz.status_code == 200
    assert "30 days" in legit_xyz.json()["answer"] or "refund" in legit_xyz.json()["answer"].lower()
