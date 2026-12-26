from __future__ import annotations

import hashlib
import hmac
import logging
from datetime import datetime, timezone
from typing import Any

import httpx

from app.config import Settings
from app.models import IncomingMessage

logger = logging.getLogger(__name__)


def verify_webhook_signature(
    raw_body: bytes,
    signature_header: str | None,
    app_secret: str,
) -> bool:
    """Verify Meta X-Hub-Signature-256 HMAC header using constant-time comparison.

    When app_secret is empty (local development), verification is skipped and returns True.
    """
    if not app_secret:
        return True
    if not signature_header or not signature_header.startswith("sha256="):
        return False

    expected_digest = hmac.new(
        app_secret.encode("utf-8"),
        raw_body,
        hashlib.sha256,
    ).hexdigest()
    provided_digest = signature_header.split("sha256=", 1)[1].strip()
    return hmac.compare_digest(expected_digest, provided_digest)


def _extract_message_text(msg: dict[str, Any]) -> tuple[str, str]:
    """Extract normalized text and message_type from a Meta WhatsApp message object."""
    msg_type = msg.get("type", "unknown")

    if msg_type == "text":
        body = msg.get("text", {}).get("body", "").strip()
        return body, "text"

    if msg_type == "interactive":
        interactive = msg.get("interactive", {})
        if interactive.get("type") == "button_reply":
            return interactive.get("button_reply", {}).get("title", "").strip(), "interactive"
        if interactive.get("type") == "list_reply":
            reply = interactive.get("list_reply", {})
            title = reply.get("title", "").strip()
            desc = reply.get("description", "").strip()
            return f"{title}: {desc}".strip(": "), "interactive"

    if msg_type == "button":
        return msg.get("button", {}).get("text", "").strip(), "button"

    if msg_type in {"image", "video", "document"}:
        caption = msg.get(msg_type, {}).get("caption", "").strip()
        filename = msg.get(msg_type, {}).get("filename", "").strip()
        label = f"[{msg_type.capitalize()} attached{': ' + filename if filename else ''}]"
        return f"{label} {caption}".strip(), msg_type

    if msg_type == "audio":
        return "[Voice note attached — transcription required]", "audio"

    if msg_type == "location":
        loc = msg.get("location", {})
        name = loc.get("name") or f"{loc.get('latitude')}, {loc.get('longitude')}"
        return f"[Shared location: {name}]", "location"

    return f"[Unsupported WhatsApp message type: {msg_type}]", msg_type


def parse_meta_webhook(payload: dict[str, Any]) -> list[IncomingMessage]:
    """Parse Meta WhatsApp Cloud API webhook payload into normalized IncomingMessage items.

    Status-only webhooks (sent/delivered/read) return an empty list.
    """
    messages: list[IncomingMessage] = []
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            value = change.get("value", {})
            contacts = {
                c.get("wa_id"): c.get("profile", {}).get("name", "Customer")
                for c in value.get("contacts", [])
                if c.get("wa_id")
            }
            for msg in value.get("messages", []):
                sender_id = str(msg.get("from", "")).strip()
                msg_id = str(msg.get("id", "")).strip()
                if not sender_id or not msg_id:
                    continue

                text, msg_type = _extract_message_text(msg)
                ts_raw = msg.get("timestamp")
                try:
                    timestamp = datetime.fromtimestamp(int(ts_raw), tz=timezone.utc).isoformat()
                except (TypeError, ValueError):
                    timestamp = datetime.now(timezone.utc).isoformat()

                messages.append(
                    IncomingMessage(
                        message_id=msg_id,
                        sender_wa_id=sender_id,
                        sender_name=contacts.get(sender_id, "Customer"),
                        text=text or "[Empty message]",
                        message_type=msg_type,
                        timestamp=timestamp,
                        raw_payload=msg,
                    )
                )
    return messages


class WhatsAppClient:
    """Thin async client for Meta WhatsApp Business Cloud API with safe dry-run mode."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    @property
    def base_url(self) -> str:
        return (
            f"https://graph.facebook.com/{self.settings.whatsapp_api_version}"
            f"/{self.settings.whatsapp_phone_number_id}/messages"
        )

    async def send_text_message(self, recipient_wa_id: str, text: str) -> dict[str, Any]:
        """Send a WhatsApp text message, or log a dry-run delivery when unconfigured."""
        if not self.settings.whatsapp_configured or not self.settings.send_whatsapp_replies:
            logger.info(
                "WhatsApp dry-run outbound to=%s text=%s",
                recipient_wa_id,
                text[:120],
            )
            return {
                "mode": "dry_run",
                "delivered": True,
                "recipient": recipient_wa_id,
            }

        headers = {
            "Authorization": f"Bearer {self.settings.whatsapp_access_token}",
            "Content-Type": "application/json",
        }
        payload = {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": recipient_wa_id,
            "type": "text",
            "text": {"preview_url": False, "body": text},
        }
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(self.base_url, headers=headers, json=payload)
            resp.raise_for_status()
            data = resp.json()
            return {"mode": "live", "delivered": True, "response": data}

    async def mark_as_read(self, message_id: str) -> None:
        if not self.settings.whatsapp_configured or not self.settings.send_whatsapp_replies:
            return
        headers = {
            "Authorization": f"Bearer {self.settings.whatsapp_access_token}",
            "Content-Type": "application/json",
        }
        payload = {
            "messaging_product": "whatsapp",
            "status": "read",
            "message_id": message_id,
        }
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                await client.post(self.base_url, headers=headers, json=payload)
        except httpx.HTTPError as exc:
            logger.warning("Failed to mark WhatsApp message %s as read: %s", message_id, exc)
