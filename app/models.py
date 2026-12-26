from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class Category(str, Enum):
    ACCOUNT_SECURITY = "account_security"
    BILLING = "billing"
    REFUND_RETURN = "refund_return"
    ORDER_STATUS = "order_status"
    TECHNICAL = "technical"
    SALES_INQUIRY = "sales_inquiry"
    GENERAL = "general"


class Priority(str, Enum):
    URGENT = "urgent"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class Sentiment(str, Enum):
    POSITIVE = "positive"
    NEUTRAL = "neutral"
    FRUSTRATED = "frustrated"
    ANGRY = "angry"


class TicketStatus(str, Enum):
    OPEN = "open"
    AUTO_RESOLVED = "auto_resolved"
    ESCALATED = "escalated"
    RESOLVED = "resolved"


class MessageDirection(str, Enum):
    INBOUND = "inbound"
    OUTBOUND = "outbound"


class IncomingMessage(BaseModel):
    message_id: str
    sender_wa_id: str
    sender_name: str = "Customer"
    text: str
    message_type: str = "text"
    timestamp: str = Field(default_factory=utc_now_iso)
    raw_payload: dict[str, Any] = Field(default_factory=dict)


class TriageResult(BaseModel):
    category: Category = Category.GENERAL
    priority: Priority = Priority.MEDIUM
    sentiment: Sentiment = Sentiment.NEUTRAL
    language: str = "en"
    confidence: float = Field(default=0.7, ge=0.0, le=1.0)
    summary: str = ""
    extracted_entities: dict[str, Any] = Field(default_factory=dict)
    suggested_reply: str = ""
    can_auto_resolve: bool = False
    needs_human: bool = False
    escalation_reason: str | None = None
    engine_used: str = "rules"


class RoutingDecision(BaseModel):
    queue: str
    sla_minutes: int
    status: TicketStatus
    should_auto_reply: bool
    should_escalate: bool
    escalation_reason: str | None = None
    reply_text: str


class SimulateMessageRequest(BaseModel):
    sender_wa_id: str = Field(default="919876543210", min_length=5, max_length=32)
    sender_name: str = Field(default="Aarav Mehta", min_length=1, max_length=120)
    text: str = Field(..., min_length=1, max_length=4096)


class TicketUpdateRequest(BaseModel):
    status: TicketStatus | None = None
    priority: Priority | None = None
    assigned_queue: str | None = None
    category: Category | None = None


class ReplyRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=4096)
    resolve_ticket: bool = False
