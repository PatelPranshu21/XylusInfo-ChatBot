import pytest
from backend.tests.conftest import ADMIN_HEADERS
from backend.security.authentication import verify_session_token


def test_widget_public_config_and_session(client):
    """
    Test 6: Widget integration
    - Retrieve public widget config
    - Verify customization fields (title, welcome message, colors)
    - Verify scoped JWT session token creation and validity
    - Verify widget static file endpoints (/widget/widget.js, /widget/style.css)
    """
    # 1. Register customized website
    reg_resp = client.post(
        "/api/websites",
        headers=ADMIN_HEADERS,
        json={
            "website_name": "HealthCorp Clinic",
            "domain": "healthcorp.org",
            "widget_title": "Health Assistant",
            "welcome_message": "Hello, how can I help you book an appointment today?",
            "primary_color": "#10B981",
            "position": "left",
        },
    )
    assert reg_resp.status_code == 201
    public_id = reg_resp.json()["public_website_id"]
    website_id = reg_resp.json()["id"]

    # 2. Fetch public widget config (no admin auth required)
    config_resp = client.get(f"/api/widget/config/{public_id}")
    assert config_resp.status_code == 200
    cfg = config_resp.json()
    assert cfg["widget_title"] == "Health Assistant"
    assert cfg["welcome_message"] == "Hello, how can I help you book an appointment today?"
    assert cfg["primary_color"] == "#10B981"
    assert cfg["position"] == "left"
    assert cfg["website_name"] == "HealthCorp Clinic"

    # 3. Create scoped session token
    sess_resp = client.post(
        "/api/widget/session",
        json={"public_website_id": public_id},
    )
    assert sess_resp.status_code == 200
    sess_data = sess_resp.json()
    token = sess_data["session_token"]
    assert token and len(token) > 20

    # 4. Verify decoded token contents
    payload = verify_session_token(token)
    assert payload["sub"] == website_id
    assert payload["pub_id"] == public_id
    assert payload["sid"] == sess_data["session_id"]
    assert payload["exp"] > payload["iat"]

    # 5. Verify widget static files exist and are served
    js_resp = client.get("/widget/widget.js")
    assert js_resp.status_code == 200
    assert "data-website-id" in js_resp.text

    css_resp = client.get("/widget/style.css")
    assert css_resp.status_code == 200
    assert "--ai-chat-primary" in css_resp.text

    demo_resp = client.get("/widget/demo.html")
    assert demo_resp.status_code == 200
    assert "Integration Snippet" in demo_resp.text
