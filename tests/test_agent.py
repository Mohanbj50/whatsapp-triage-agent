from __future__ import annotations

import hashlib
import hmac
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.whatsapp import parse_meta_webhook


def _make_client(tmp_path: Path, app_secret: str = "test-secret") -> TestClient:
    settings = Settings(
        database_path=str(tmp_path / "test_triage.db"),
        whatsapp_verify_token="verify-123",
        whatsapp_app_secret=app_secret,
        triage_provider="rules",
        auto_reply_enabled=True,
        send_whatsapp_replies=False,
    )
    app = create_app(settings)
    return TestClient(app)


def _sign(body: bytes, secret: str) -> str:
    digest = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def _meta_payload(message_id: str, sender: str, name: str, text: str) -> dict:
    return {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "123456",
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "contacts": [{"wa_id": sender, "profile": {"name": name}}],
                            "messages": [
                                {
                                    "from": sender,
                                    "id": message_id,
                                    "timestamp": "1735200000",
                                    "type": "text",
                                    "text": {"body": text},
                                }
                            ],
                        },
                    }
                ],
            }
        ],
    }


def test_health_and_dashboard(tmp_path: Path) -> None:
    client = _make_client(tmp_path)
    health = client.get("/api/health")
    assert health.status_code == 200
    body = health.json()
    assert body["status"] == "ok"
    assert body["active_triage_provider"] == "rules"
    assert body["whatsapp_mode"] == "dry_run"

    page = client.get("/")
    assert page.status_code == 200
    assert "WhatsApp Triage Console" in page.text


def test_webhook_verification(tmp_path: Path) -> None:
    client = _make_client(tmp_path)
    ok = client.get(
        "/webhook",
        params={"hub.mode": "subscribe", "hub.verify_token": "verify-123", "hub.challenge": "98765"},
    )
    assert ok.status_code == 200
    assert ok.text == "98765"

    bad = client.get(
        "/webhook",
        params={"hub.mode": "subscribe", "hub.verify_token": "wrong", "hub.challenge": "98765"},
    )
    assert bad.status_code == 403


def test_webhook_hmac_signature_and_deduplication(tmp_path: Path) -> None:
    client = _make_client(tmp_path, app_secret="super-secret")
    payload = _meta_payload(
        "wamid.001",
        "919820011223",
        "Priya Nair",
        "URGENT! Someone hacked my account and made an unauthorized charge of ₹4,999!",
    )
    raw = json.dumps(payload).encode("utf-8")

    # Missing/invalid signature rejected
    rejected = client.post("/webhook", content=raw, headers={"Content-Type": "application/json"})
    assert rejected.status_code == 401

    bad_sig = client.post(
        "/webhook",
        content=raw,
        headers={"Content-Type": "application/json", "X-Hub-Signature-256": "sha256=deadbeef"},
    )
    assert bad_sig.status_code == 401

    # Valid signature processed and escalated
    valid = client.post(
        "/webhook",
        content=raw,
        headers={"Content-Type": "application/json", "X-Hub-Signature-256": _sign(raw, "super-secret")},
    )
    assert valid.status_code == 200
    data = valid.json()
    assert data["received"] == 1
    result = data["results"][0]
    assert result["status"] == "processed"
    assert result["triage"]["category"] == "account_security"
    assert result["triage"]["priority"] == "urgent"
    assert result["routing"]["queue"] == "trust-and-safety"
    assert result["routing"]["status"] == "escalated"
    assert result["routing"]["sla_minutes"] == 15
    assert result["triage"]["extracted_entities"]["amount"] == "₹4,999"

    # Retried identical message_id is deduplicated
    dup = client.post(
        "/webhook",
        content=raw,
        headers={"Content-Type": "application/json", "X-Hub-Signature-256": _sign(raw, "super-secret")},
    )
    assert dup.status_code == 200
    assert dup.json()["results"][0]["status"] == "duplicate"


def test_parse_meta_webhook_variants() -> None:
    payload = {
        "entry": [
            {
                "changes": [
                    {
                        "value": {
                            "contacts": [{"wa_id": "15551234567", "profile": {"name": "Alex"}}],
                            "messages": [
                                {
                                    "from": "15551234567",
                                    "id": "m1",
                                    "type": "interactive",
                                    "interactive": {
                                        "type": "button_reply",
                                        "button_reply": {"title": "Track Order"},
                                    },
                                },
                                {
                                    "from": "15551234567",
                                    "id": "m2",
                                    "type": "image",
                                    "image": {"caption": "Damaged box on arrival"},
                                },
                                {"from": "15551234567", "id": "m3", "type": "audio"},
                            ],
                        }
                    }
                ]
            }
        ]
    }
    parsed = parse_meta_webhook(payload)
    assert len(parsed) == 3
    assert parsed[0].text == "Track Order"
    assert "Damaged box on arrival" in parsed[1].text
    assert "Voice note" in parsed[2].text

    # Status-only webhooks yield zero messages
    assert parse_meta_webhook({"entry": [{"changes": [{"value": {"statuses": [{"id": "s1"}]}}]}]}) == []


def test_simulate_threading_auto_resolve_and_agent_reply(tmp_path: Path) -> None:
    client = _make_client(tmp_path)

    # 1. Auto-resolved FAQ
    faq = client.post(
        "/api/simulate",
        json={
            "sender_name": "Kabir Singh",
            "sender_wa_id": "919700554433",
            "text": "What are your customer support hours today?",
        },
    ).json()
    assert faq["routing"]["status"] == "auto_resolved"
    assert faq["delivery"]["mode"] == "dry_run"

    # 2. Billing issue + follow-up merged into same active ticket
    first = client.post(
        "/api/simulate",
        json={
            "sender_name": "Rohan Sharma",
            "sender_wa_id": "919811122334",
            "text": "I was charged twice for order #ORD-48291 ($89.00). Please help!",
        },
    ).json()
    assert first["triage"]["category"] == "billing"
    assert first["triage"]["extracted_entities"]["order_id"] == "ORD-48291"
    ticket_id = first["ticket_id"]

    followup = client.post(
        "/api/simulate",
        json={
            "sender_name": "Rohan Sharma",
            "sender_wa_id": "919811122334",
            "text": "My email is rohan@example.com — can I speak to a human agent?",
        },
    ).json()
    assert followup["ticket_id"] == ticket_id
    assert followup["ticket"]["extracted_entities"]["order_id"] == "ORD-48291"
    assert followup["ticket"]["extracted_entities"]["email"] == "rohan@example.com"
    assert followup["ticket"]["status"] == "escalated"

    # 3. Human agent reply & resolve
    replied = client.post(
        f"/api/tickets/{ticket_id}/reply",
        json={
            "text": "Hi Rohan, we confirmed the duplicate charge and initiated a full refund.",
            "resolve_ticket": True,
        },
    )
    assert replied.status_code == 200
    assert replied.json()["ticket"]["status"] == "resolved"

    # 4. Stats reflect both tickets
    stats = client.get("/api/stats").json()
    assert stats["total_tickets"] == 2
    assert stats["auto_resolved_tickets"] == 1
    assert stats["resolved_tickets"] == 1
    assert stats["auto_resolution_rate"] == 50.0


def test_patch_ticket_and_404(tmp_path: Path) -> None:
    client = _make_client(tmp_path)
    assert client.get("/api/tickets/999").status_code == 404

    sim = client.post(
        "/api/simulate",
        json={"sender_name": "Vikram", "sender_wa_id": "919880112233", "text": "Need enterprise pricing demo"},
    ).json()
    tid = sim["ticket_id"]

    patched = client.patch(
        f"/api/tickets/{tid}",
        json={"priority": "high", "assigned_queue": "sales"},
    )
    assert patched.status_code == 200
    assert patched.json()["priority"] == "high"
    assert patched.json()["assigned_queue"] == "sales"


def test_dashboard_and_api_auth_protection(tmp_path: Path) -> None:
    settings = Settings(
        database_path=str(tmp_path / "auth_triage.db"),
        whatsapp_verify_token="verify-123",
        whatsapp_app_secret="test-secret",
        dashboard_username="ops",
        dashboard_password="secret-password",
        admin_api_key="adm-key-xyz",
        triage_provider="rules",
    )
    client = TestClient(create_app(settings))

    # Public endpoints stay accessible without dashboard auth
    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json()["auth_enabled"] is True

    verify = client.get(
        "/webhook",
        params={"hub.mode": "subscribe", "hub.verify_token": "verify-123", "hub.challenge": "ok"},
    )
    assert verify.status_code == 200

    # Protected routes return 401 without credentials
    dash_unauth = client.get("/")
    assert dash_unauth.status_code == 401
    assert "Basic" in dash_unauth.headers.get("www-authenticate", "")
    assert client.get("/api/tickets").status_code == 401
    assert client.get("/api/config").status_code == 401
    assert client.post("/api/simulate", json={"text": "hi"}).status_code == 401

    # HTTP Basic Auth works
    assert client.get("/", auth=("ops", "secret-password")).status_code == 200
    assert client.get("/api/tickets", auth=("ops", "secret-password")).status_code == 200
    assert client.get("/api/tickets", auth=("ops", "wrong")).status_code == 401

    # X-API-Key and Bearer token both work
    assert client.get("/api/config", headers={"X-API-Key": "adm-key-xyz"}).status_code == 200
    assert (
        client.get("/api/stats", headers={"Authorization": "Bearer adm-key-xyz"}).status_code == 200
    )
    assert client.get("/api/stats", headers={"X-API-Key": "wrong-key"}).status_code == 401


def test_custom_yaml_triage_rules_and_prompt(tmp_path: Path) -> None:
    custom_yaml = tmp_path / "custom_rules.yaml"
    custom_yaml.write_text(
        """
business:
  name: "Acme India"
  industry: "B2B SaaS"
  tone: "crisp and friendly"
  support_hours: "Mon-Fri 10 AM - 7 PM IST"
  extra_instructions: "Always mention invoice numbers when present."
default_category: "general"
default_queue: "general-support"
sla_minutes:
  urgent: 10
  high: 30
  medium: 120
  low: 480
categories:
  gst_invoice:
    label: "GST Invoice"
    queue: "finance-india"
    description: "Requests for GST tax invoices or GSTIN updates."
    default_priority: "high"
    auto_escalate: true
    auto_resolve: false
    keywords: ["gst", "gstin", "tax invoice"]
    reply_template: "Hi {sender_name}, our Finance team is preparing your GST invoice."
  general:
    label: "General"
    queue: "general-support"
    description: "Other queries"
    default_priority: "low"
""",
        encoding="utf-8",
    )
    settings = Settings(
        database_path=str(tmp_path / "custom_triage.db"),
        triage_config_path=str(custom_yaml),
        triage_provider="rules",
    )
    app = create_app(settings)
    client = TestClient(app)

    # Dynamic prompt includes custom business and category
    prompt = app.state.business_config.build_system_prompt()
    assert "Acme India" in prompt
    assert "gst_invoice" in prompt
    assert "finance-india" in prompt

    # /api/config exposes custom queue & business profile
    cfg = client.get("/api/config").json()
    assert cfg["business"]["name"] == "Acme India"
    assert "finance-india" in cfg["queues"]
    assert "gst_invoice" in cfg["categories"]

    # Rule-based classifier routes custom category cleanly with custom SLA
    res = client.post(
        "/api/simulate",
        json={
            "sender_name": "Meera Joshi",
            "sender_wa_id": "919822334455",
            "text": "Please send a GST tax invoice for INV-99210",
        },
    ).json()
    assert res["triage"]["category"] == "gst_invoice"
    assert res["triage"]["priority"] == "high"
    assert res["routing"]["queue"] == "finance-india"
    assert res["routing"]["sla_minutes"] == 30
    assert res["routing"]["status"] == "escalated"
    assert "Meera Joshi" in res["routing"]["reply_text"]
    assert res["triage"]["extracted_entities"]["order_id"] == "INV-99210"

