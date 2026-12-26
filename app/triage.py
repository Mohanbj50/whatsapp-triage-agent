from __future__ import annotations

import json
import logging
import re
from typing import Any

import httpx

from app.config import Settings
from app.models import Category, Priority, Sentiment, TriageResult

logger = logging.getLogger(__name__)

TRIAGE_SYSTEM_PROMPT = """You are an expert WhatsApp customer support triage agent.
Analyze the customer message (and any prior conversation context) and return ONLY a valid JSON object with these exact keys:
{
  "category": "account_security" | "billing" | "refund_return" | "order_status" | "technical" | "sales_inquiry" | "general",
  "priority": "urgent" | "high" | "medium" | "low",
  "sentiment": "positive" | "neutral" | "frustrated" | "angry",
  "language": "two-letter ISO code like en, hi, es",
  "confidence": 0.0 to 1.0,
  "summary": "concise 1-sentence ticket summary for support agents",
  "extracted_entities": { "order_id": "...", "amount": "...", "email": "..." },
  "suggested_reply": "warm, concise WhatsApp-ready reply (under 3 sentences, plain text)",
  "can_auto_resolve": true or false,
  "needs_human": true or false,
  "escalation_reason": "short reason if needs_human is true, else null"
}

Triage guidelines:
- Mark account_security (hacked, fraud, unauthorized charge, OTP theft, phishing) as urgent and needs_human=true.
- If the customer explicitly asks for a human/agent/manager, set needs_human=true.
- Set can_auto_resolve=true only for routine FAQs (hours, tracking lookup guidance, password reset instructions, simple info requests) with high confidence.
- Keep suggested_reply helpful, empathetic, and never promise refunds or account actions you cannot execute."""

ORDER_ID_PATTERN = re.compile(r"\b(?:ORD|ORDER|INV|TXN)[-_#]?\d{3,12}\b|#\d{4,12}\b", re.IGNORECASE)
EMAIL_PATTERN = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
AMOUNT_PATTERN = re.compile(
    r"(?:\$|₹|€|£|USD|INR|EUR)\s?\d+(?:,\d{2,3})*(?:\.\d{1,2})?",
    re.IGNORECASE,
)


def _extract_entities(text: str) -> dict[str, Any]:
    entities: dict[str, Any] = {}
    order_match = ORDER_ID_PATTERN.search(text)
    if order_match:
        entities["order_id"] = order_match.group(0).upper()
    email_match = EMAIL_PATTERN.search(text)
    if email_match:
        entities["email"] = email_match.group(0)
    amount_match = AMOUNT_PATTERN.search(text)
    if amount_match:
        entities["amount"] = amount_match.group(0)
    return entities


def _detect_sentiment(text: str) -> Sentiment:
    lower = text.lower()
    angry_terms = [
        "scam", "fraud", "unacceptable", "worst", "lawsuit", "sue", "furious",
        "terrible", "pathetic", "ridiculous", "theft", "stolen", "disgusting",
    ]
    frustrated_terms = [
        "still waiting", "not working", "broken", "failed", "disappointed",
        "frustrated", "delayed", "again", "already asked", "urgent", "asap",
        "horrible", "issue", "problem", "angry", "upset",
    ]
    positive_terms = ["thank you", "thanks", "awesome", "great", "love", "appreciate"]

    if any(t in lower for t in angry_terms) or (text.count("!") >= 3 and len(text) > 10):
        return Sentiment.ANGRY
    if any(t in lower for t in frustrated_terms):
        return Sentiment.FRUSTRATED
    if any(t in lower for t in positive_terms) and not any(
        w in lower for w in ["but", "not", "never", "still"]
    ):
        return Sentiment.POSITIVE
    return Sentiment.NEUTRAL


def _build_summary(text: str, category: Category, entities: dict[str, Any]) -> str:
    clean = " ".join(text.strip().split())
    snippet = clean[:100] + ("..." if len(clean) > 100 else "")
    suffix = f" (Ref: {entities['order_id']})" if "order_id" in entities else ""
    return f"[{category.value.replace('_', ' ').title()}] {snippet}{suffix}"


class RuleBasedTriageEngine:
    """Zero-dependency deterministic triage classifier for offline testing and LLM fallback."""

    def classify(self, text: str, sender_name: str = "Customer") -> TriageResult:
        lower = text.lower()
        entities = _extract_entities(text)
        sentiment = _detect_sentiment(text)
        asks_human = any(
            phrase in lower
            for phrase in [
                "human", "real agent", "live agent", "speak to someone",
                "talk to someone", "manager", "supervisor", "representative",
            ]
        )

        # Priority-ordered intent matching
        if any(
            k in lower
            for k in [
                "hacked", "unauthorized", "fraud", "compromised", "scam",
                "stolen card", "account takeover", "someone else logged", "otp",
            ]
        ):
            category = Category.ACCOUNT_SECURITY
            priority = Priority.URGENT
            confidence = 0.94
            needs_human = True
            can_auto_resolve = False
            escalation_reason = "Potential account compromise or unauthorized activity"
            reply = (
                f"Hi {sender_name}, we treat account security with top urgency. "
                "I've escalated this directly to our Security team for immediate review. "
                "Please do not share your password or OTP with anyone."
            )

        elif any(
            k in lower
            for k in ["refund", "return", "money back", "cancel order", "cancellation", "damaged item"]
        ):
            category = Category.REFUND_RETURN
            priority = Priority.HIGH if sentiment in {Sentiment.ANGRY, Sentiment.FRUSTRATED} else Priority.MEDIUM
            confidence = 0.87
            needs_human = True
            can_auto_resolve = False
            escalation_reason = "Refund/return request requires agent verification"
            ref = f" for {entities['order_id']}" if "order_id" in entities else ""
            reply = (
                f"Hi {sender_name}, I'm sorry for the trouble{ref}. "
                "I've routed your refund/return request to our Billing & Returns team who will review it shortly. "
                "If you have your order ID or a photo of the item, feel free to reply here."
            )

        elif any(
            k in lower
            for k in [
                "charged twice", "double charge", "invoice", "billing", "payment failed",
                "credit card", "upi", "subscription", "receipt", "overcharged", "deducted",
            ]
        ):
            category = Category.BILLING
            is_urgent_billing = any(k in lower for k in ["charged twice", "double charge", "overcharged", "deducted"])
            priority = Priority.HIGH if is_urgent_billing or sentiment == Sentiment.ANGRY else Priority.MEDIUM
            confidence = 0.86
            needs_human = True if is_urgent_billing or asks_human else False
            can_auto_resolve = not needs_human and "invoice" in lower
            escalation_reason = "Billing discrepancy requires manual check" if needs_human else None
            reply = (
                f"Hi {sender_name}, thanks for flagging this billing issue. "
                "I've created a high-priority ticket for our Billing team to verify your transaction. "
                "You'll receive an update right here on WhatsApp."
                if needs_human
                else f"Hi {sender_name}, I've received your billing question and queued it for review. "
                "You can also download invoices anytime from Account → Billing History."
            )

        elif any(
            k in lower
            for k in [
                "where is my order", "track", "tracking", "delivery", "shipping",
                "shipment", "delayed", "package", "courier", "ord-", "order status",
            ]
        ):
            category = Category.ORDER_STATUS
            priority = Priority.HIGH if "delayed" in lower or sentiment == Sentiment.ANGRY else Priority.MEDIUM
            has_order_id = "order_id" in entities
            confidence = 0.89 if has_order_id else 0.78
            needs_human = sentiment == Sentiment.ANGRY or asks_human
            can_auto_resolve = not needs_human and "track" in lower
            escalation_reason = "Angry customer on delayed delivery" if needs_human else None
            if has_order_id:
                reply = (
                    f"Hi {sender_name}, I found reference {entities['order_id']} in your message. "
                    "Our Logistics team is checking the latest courier scan and will update you here shortly. "
                    "In the meantime, live tracking is available in Account → Orders."
                )
            else:
                reply = (
                    f"Hi {sender_name}, I'd be happy to help track your order! "
                    "Could you please reply with your order ID (for example, #ORD-12345)?"
                )

        elif any(
            k in lower
            for k in [
                "error", "bug", "crash", "not loading", "500", "404", "api",
                "outage", "down", "login", "sign in", "broken", "doesn't work", "can't access",
            ]
        ):
            category = Category.TECHNICAL
            if "password" in lower or "reset password" in lower or "forgot password" in lower:
                priority = Priority.LOW
                confidence = 0.90
                needs_human = asks_human
                can_auto_resolve = not asks_human
                escalation_reason = "Customer requested a human agent" if asks_human else None
                reply = (
                    f"Hi {sender_name}, you can reset your password anytime by clicking "
                    "'Forgot Password' on the login screen. A reset link will arrive by email within 2 minutes. "
                    "Reply 'agent' if you still can't get in."
                )
            else:
                is_outage = any(k in lower for k in ["outage", "down", "500", "crash"])
                priority = Priority.HIGH if is_outage or sentiment == Sentiment.ANGRY else Priority.MEDIUM
                confidence = 0.84
                needs_human = True if is_outage or asks_human else False
                can_auto_resolve = False
                escalation_reason = "Potential service outage or critical bug" if is_outage else None
                reply = (
                    f"Hi {sender_name}, thanks for reporting this technical issue. "
                    "I've logged it for our Engineering Support queue. "
                    "If possible, share a screenshot or your device/app version so we can fix it faster."
                )

        elif any(
            k in lower
            for k in ["pricing", "price", "quote", "enterprise", "demo", "bulk", "plan", "upgrade", "buy"]
        ):
            category = Category.SALES_INQUIRY
            priority = Priority.MEDIUM
            confidence = 0.85
            needs_human = asks_human or "enterprise" in lower or "bulk" in lower
            can_auto_resolve = False
            escalation_reason = "High-value sales inquiry" if needs_human else None
            reply = (
                f"Hi {sender_name}, thanks for your interest! "
                "I've shared your inquiry with our Sales team, and a specialist will follow up shortly. "
                "Feel free to share your team size or timeline so we can tailor a quote."
            )

        elif any(
            k in lower
            for k in ["hours", "open today", "timing", "when are you open", "contact email", "support hours"]
        ):
            category = Category.GENERAL
            priority = Priority.LOW
            confidence = 0.92
            needs_human = asks_human
            can_auto_resolve = not asks_human
            escalation_reason = "Customer requested a human agent" if asks_human else None
            reply = (
                f"Hi {sender_name}, our human support team is available Monday–Saturday, "
                "9:00 AM to 8:00 PM IST, and automated triage is live 24/7. "
                "Reply anytime if there's something specific I can help with!"
            )

        else:
            category = Category.GENERAL
            priority = Priority.MEDIUM if asks_human or sentiment in {Sentiment.ANGRY, Sentiment.FRUSTRATED} else Priority.LOW
            confidence = 0.62
            needs_human = asks_human or sentiment == Sentiment.ANGRY
            can_auto_resolve = False
            escalation_reason = (
                "Customer explicitly requested human support"
                if asks_human
                else ("Negative sentiment requires human attention" if sentiment == Sentiment.ANGRY else None)
            )
            reply = (
                f"Hi {sender_name}, thanks for reaching out! "
                "I've logged your message for our support team and an agent will respond soon. "
                "Could you share a few more details (like an order ID or screenshot) while we connect you?"
            )

        # Force escalation if customer explicitly asks for a human or is angry
        if asks_human and not needs_human:
            needs_human = True
            can_auto_resolve = False
            escalation_reason = "Customer explicitly requested a human agent"
        if sentiment == Sentiment.ANGRY and priority == Priority.LOW:
            priority = Priority.HIGH

        return TriageResult(
            category=category,
            priority=priority,
            sentiment=sentiment,
            language="en",
            confidence=confidence,
            summary=_build_summary(text, category, entities),
            extracted_entities=entities,
            suggested_reply=reply,
            can_auto_resolve=can_auto_resolve,
            needs_human=needs_human,
            escalation_reason=escalation_reason,
            engine_used="rules",
        )


def _parse_json_response(raw_text: str, engine_name: str) -> TriageResult:
    cleaned = raw_text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.IGNORECASE | re.DOTALL).strip()
    data = json.loads(cleaned)
    data["engine_used"] = engine_name
    return TriageResult.model_validate(data)


class TriageEngine:
    """Modular triage engine supporting Gemini, OpenAI-compatible APIs, and deterministic fallback."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.rules = RuleBasedTriageEngine()

    async def triage(
        self,
        text: str,
        sender_name: str = "Customer",
        history: list[dict[str, str]] | None = None,
    ) -> TriageResult:
        provider = self.settings.active_triage_provider
        if provider == "rules":
            return self.rules.classify(text, sender_name=sender_name)

        user_prompt = self._build_user_prompt(text, sender_name, history)
        try:
            if provider == "gemini":
                return await self._call_gemini(user_prompt)
            if provider == "openai":
                return await self._call_openai(user_prompt)
        except Exception as exc:  # noqa: BLE001 — never drop an inbound support message
            logger.warning("LLM triage via %s failed (%s); falling back to rules", provider, exc)

        fallback = self.rules.classify(text, sender_name=sender_name)
        fallback.engine_used = "rules_fallback"
        return fallback

    def _build_user_prompt(
        self,
        text: str,
        sender_name: str,
        history: list[dict[str, str]] | None,
    ) -> str:
        lines = [f"Customer name: {sender_name}"]
        if history:
            lines.append("Recent conversation context:")
            for item in history[-5:]:
                role = item.get("direction", "inbound")
                lines.append(f"- {role}: {item.get('body', '')}")
        lines.append(f"Latest message to triage: {text}")
        return "\n".join(lines)

    async def _call_gemini(self, user_prompt: str) -> TriageResult:
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self.settings.gemini_model}:generateContent"
        )
        payload = {
            "system_instruction": {"parts": [{"text": TRIAGE_SYSTEM_PROMPT}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": {
                "temperature": 0.1,
                "responseMimeType": "application/json",
            },
        }
        headers = {"x-goog-api-key": self.settings.gemini_api_key}
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.post(url, headers=headers, json=payload)
            resp.raise_for_status()
            data = resp.json()
        raw_text = data["candidates"][0]["content"]["parts"][0]["text"]
        return _parse_json_response(raw_text, f"gemini:{self.settings.gemini_model}")

    async def _call_openai(self, user_prompt: str) -> TriageResult:
        url = f"{self.settings.openai_base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.settings.openai_api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": self.settings.openai_model,
            "temperature": 0.1,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": TRIAGE_SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt},
            ],
        }
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.post(url, headers=headers, json=payload)
            resp.raise_for_status()
            data = resp.json()
        raw_text = data["choices"][0]["message"]["content"]
        return _parse_json_response(raw_text, f"openai:{self.settings.openai_model}")
