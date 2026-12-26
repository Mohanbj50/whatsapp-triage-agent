from __future__ import annotations

import logging
from typing import Any

import httpx

from app.config import Settings
from app.models import Category, Priority, RoutingDecision, Sentiment, TicketStatus, TriageResult

logger = logging.getLogger(__name__)

QUEUE_MAP: dict[Category, str] = {
    Category.ACCOUNT_SECURITY: "trust-and-safety",
    Category.BILLING: "billing",
    Category.REFUND_RETURN: "billing-returns",
    Category.ORDER_STATUS: "logistics",
    Category.TECHNICAL: "tech-support",
    Category.SALES_INQUIRY: "sales",
    Category.GENERAL: "general-support",
}

SLA_MINUTES_MAP: dict[Priority, int] = {
    Priority.URGENT: 15,
    Priority.HIGH: 60,
    Priority.MEDIUM: 240,
    Priority.LOW: 720,
}


def compute_routing_decision(triage: TriageResult, settings: Settings) -> RoutingDecision:
    """Apply deterministic business policy to convert a TriageResult into a RoutingDecision."""
    queue = QUEUE_MAP.get(triage.category, "general-support")
    sla_minutes = SLA_MINUTES_MAP.get(triage.priority, 240)

    should_escalate = (
        triage.needs_human
        or triage.category == Category.ACCOUNT_SECURITY
        or triage.priority == Priority.URGENT
        or triage.sentiment == Sentiment.ANGRY
    )

    escalation_reason = triage.escalation_reason
    if should_escalate and not escalation_reason:
        if triage.category == Category.ACCOUNT_SECURITY:
            escalation_reason = "Security-sensitive issue requires immediate human review"
        elif triage.priority == Priority.URGENT:
            escalation_reason = "Urgent priority SLA breach risk"
        elif triage.sentiment == Sentiment.ANGRY:
            escalation_reason = "Highly negative customer sentiment"
        else:
            escalation_reason = "Flagged for human review"

    can_resolve_automatically = (
        not should_escalate
        and triage.can_auto_resolve
        and triage.confidence >= settings.auto_resolve_confidence_threshold
    )

    if should_escalate:
        status = TicketStatus.ESCALATED
    elif can_resolve_automatically:
        status = TicketStatus.AUTO_RESOLVED
    else:
        status = TicketStatus.OPEN

    should_auto_reply = settings.auto_reply_enabled and bool(triage.suggested_reply.strip())

    return RoutingDecision(
        queue=queue,
        sla_minutes=sla_minutes,
        status=status,
        should_auto_reply=should_auto_reply,
        should_escalate=should_escalate,
        escalation_reason=escalation_reason,
        reply_text=triage.suggested_reply.strip(),
    )


class EscalationDispatcher:
    """Sends escalation notifications to Slack, Zendesk, Freshdesk, n8n, or any webhook."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    async def dispatch(
        self,
        ticket: dict[str, Any],
        triage: TriageResult,
        routing: RoutingDecision,
    ) -> dict[str, Any]:
        payload = {
            "event": "ticket.escalated",
            "ticket_id": ticket["id"],
            "sender_name": ticket["sender_name"],
            "sender_wa_id": ticket["sender_wa_id"],
            "queue": routing.queue,
            "priority": triage.priority.value,
            "category": triage.category.value,
            "sentiment": triage.sentiment.value,
            "sla_minutes": routing.sla_minutes,
            "reason": routing.escalation_reason,
            "summary": triage.summary,
            "entities": triage.extracted_entities,
            # Friendly text field so Slack incoming webhooks work directly too
            "text": (
                f"🚨 *Escalated WhatsApp Ticket #{ticket['id']}* "
                f"({triage.priority.value.upper()} • `{routing.queue}`)\n"
                f"*Customer:* {ticket['sender_name']} (`{ticket['sender_wa_id']}`)\n"
                f"*Reason:* {routing.escalation_reason}\n"
                f"*Summary:* {triage.summary}"
            ),
        }

        if not self.settings.escalation_webhook_url:
            logger.info(
                "Escalation dry-run ticket=%s queue=%s reason=%s",
                ticket["id"],
                routing.queue,
                routing.escalation_reason,
            )
            return {"mode": "dry_run", "sent": False}

        headers = {"Content-Type": "application/json"}
        if self.settings.escalation_webhook_token:
            headers["Authorization"] = f"Bearer {self.settings.escalation_webhook_token}"

        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post(
                    self.settings.escalation_webhook_url,
                    headers=headers,
                    json=payload,
                )
                resp.raise_for_status()
            return {"mode": "live", "sent": True, "status_code": resp.status_code}
        except httpx.HTTPError as exc:
            logger.warning("Escalation webhook failed for ticket %s: %s", ticket["id"], exc)
            return {"mode": "live", "sent": False, "error": str(exc)}
