from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)


class BusinessProfile(BaseModel):
    name: str = "Support"
    industry: str = "General"
    tone: str = "warm, concise, empathetic, plain text"
    support_hours: str = "Monday-Saturday, 9:00 AM to 8:00 PM IST (automated triage is live 24/7)"
    extra_instructions: str = ""


class EscalationPolicy(BaseModel):
    escalate_on_angry_sentiment: bool = True
    escalate_on_urgent_priority: bool = True
    human_request_phrases: list[str] = Field(
        default_factory=lambda: [
            "human",
            "real agent",
            "live agent",
            "speak to someone",
            "talk to someone",
            "manager",
            "supervisor",
            "representative",
        ]
    )


class CategoryConfig(BaseModel):
    label: str
    queue: str
    description: str = ""
    default_priority: str = "medium"
    auto_escalate: bool = False
    auto_resolve: bool = False
    keywords: list[str] = Field(default_factory=list)
    reply_template: str | None = None


class BusinessTriageConfig(BaseModel):
    business: BusinessProfile = Field(default_factory=BusinessProfile)
    default_category: str = "general"
    default_queue: str = "general-support"
    sla_minutes: dict[str, int] = Field(
        default_factory=lambda: {"urgent": 15, "high": 60, "medium": 240, "low": 720}
    )
    escalation: EscalationPolicy = Field(default_factory=EscalationPolicy)
    categories: dict[str, CategoryConfig] = Field(default_factory=dict)

    def queue_for_category(self, category: str) -> str:
        cfg = self.categories.get(category)
        return cfg.queue if cfg else self.default_queue

    def all_queues(self) -> list[str]:
        seen: list[str] = []
        for cfg in self.categories.values():
            if cfg.queue not in seen:
                seen.append(cfg.queue)
        if self.default_queue not in seen:
            seen.append(self.default_queue)
        return seen

    def sla_for_priority(self, priority: str) -> int:
        return int(self.sla_minutes.get(priority, 240))

    def build_system_prompt(self) -> str:
        category_ids = list(self.categories.keys()) or ["general"]
        cat_pipe = " | ".join(f'"{cid}"' for cid in category_ids)
        cat_lines = [
            f'- "{cid}" ({cfg.label}): {cfg.description or "General inquiries"}'
            f" -> queue `{cfg.queue}`, auto_escalate={str(cfg.auto_escalate).lower()}"
            for cid, cfg in self.categories.items()
        ]
        extra = self.business.extra_instructions.strip()
        extra_block = f"\nBusiness-specific rules:\n{extra}\n" if extra else ""

        return f"""You are an expert WhatsApp customer support triage agent for {self.business.name} ({self.business.industry}).
Reply tone: {self.business.tone}.
Human support hours: {self.business.support_hours}.

Analyze the customer message (and any prior conversation context) and return ONLY a valid JSON object with these exact keys:
{{
  "category": {cat_pipe},
  "priority": "urgent" | "high" | "medium" | "low",
  "sentiment": "positive" | "neutral" | "frustrated" | "angry",
  "language": "two-letter ISO code like en, hi, es",
  "confidence": 0.0 to 1.0,
  "summary": "concise 1-sentence ticket summary for support agents",
  "extracted_entities": {{ "order_id": "...", "amount": "...", "email": "..." }},
  "suggested_reply": "WhatsApp-ready reply matching the configured tone",
  "can_auto_resolve": true or false,
  "needs_human": true or false,
  "escalation_reason": "short reason if needs_human is true, else null"
}}

Available categories:
{chr(10).join(cat_lines)}

Triage guidelines:
- If a category has auto_escalate=true, set needs_human=true and can_auto_resolve=false.
- If the customer explicitly asks for a human/agent/manager, set needs_human=true.
- Set can_auto_resolve=true only for routine FAQs (hours, tracking lookup guidance, password reset instructions, simple info requests) with high confidence.
{extra_block}""".strip()


def _default_categories() -> dict[str, CategoryConfig]:
    return {
        "account_security": CategoryConfig(
            label="Account Security",
            queue="trust-and-safety",
            description="Hacked accounts, fraud, unauthorized charges, OTP theft, phishing.",
            default_priority="urgent",
            auto_escalate=True,
            keywords=["hacked", "unauthorized", "fraud", "compromised", "scam", "otp"],
        ),
        "refund_return": CategoryConfig(
            label="Refund & Return",
            queue="billing-returns",
            description="Refunds, returns, cancellations, or damaged items.",
            default_priority="medium",
            auto_escalate=True,
            keywords=["refund", "return", "money back", "cancel order", "cancellation", "damaged item"],
        ),
        "billing": CategoryConfig(
            label="Billing & Payments",
            queue="billing",
            description="Double charges, failed payments, invoices, subscriptions.",
            default_priority="medium",
            keywords=["charged twice", "double charge", "invoice", "billing", "payment failed", "upi", "deducted"],
        ),
        "order_status": CategoryConfig(
            label="Order Status",
            queue="logistics",
            description="Order tracking, delayed deliveries, shipping updates.",
            default_priority="medium",
            keywords=["where is my order", "track", "tracking", "delivery", "delayed", "shipping", "ord-"],
        ),
        "technical": CategoryConfig(
            label="Technical Support",
            queue="tech-support",
            description="App crashes, login bugs, password resets, outages.",
            default_priority="medium",
            keywords=["error", "bug", "crash", "500", "outage", "down", "login", "password"],
        ),
        "sales_inquiry": CategoryConfig(
            label="Sales Inquiry",
            queue="sales",
            description="Pricing, quotes, enterprise demos, upgrades.",
            default_priority="medium",
            keywords=["pricing", "price", "quote", "enterprise", "demo", "bulk", "upgrade"],
        ),
        "general": CategoryConfig(
            label="General Support",
            queue="general-support",
            description="Support hours and routine general questions.",
            default_priority="low",
            keywords=["hours", "open today", "timing", "support hours"],
        ),
    }


def load_business_config(config_path: str | Path) -> BusinessTriageConfig:
    path = Path(config_path)
    if not path.exists():
        logger.warning("Triage config file %s not found; using built-in defaults", path)
        return BusinessTriageConfig(categories=_default_categories())

    raw: dict[str, Any] = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    cfg = BusinessTriageConfig.model_validate(raw)
    if not cfg.categories:
        cfg.categories = _default_categories()
    if cfg.default_category not in cfg.categories:
        cfg.default_category = next(iter(cfg.categories.keys()))
    logger.info("Loaded business triage config '%s' with %d categories", cfg.business.name, len(cfg.categories))
    return cfg
