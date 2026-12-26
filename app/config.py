from __future__ import annotations

import os
from dataclasses import dataclass
from dotenv import load_dotenv

load_dotenv()


def _as_bool(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    app_env: str = "development"
    app_name: str = "WhatsApp Triage Agent"
    database_path: str = "data/triage.db"
    triage_config_path: str = "config/triage_rules.yaml"
    auto_reply_enabled: bool = True
    auto_resolve_confidence_threshold: float = 0.80
    send_whatsapp_replies: bool = False

    # Dashboard / Admin API Auth (disabled when both password and api_key are empty)
    dashboard_username: str = "admin"
    dashboard_password: str = ""
    admin_api_key: str = ""

    # Meta WhatsApp Cloud API
    whatsapp_verify_token: str = "dev-verify-token"
    whatsapp_app_secret: str = ""
    whatsapp_access_token: str = ""
    whatsapp_phone_number_id: str = ""
    whatsapp_api_version: str = "v21.0"

    # AI Triage
    triage_provider: str = "auto"  # auto | gemini | openai | rules
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"
    openai_api_key: str = ""
    openai_base_url: str = "https://api.openai.com/v1"
    openai_model: str = "gpt-4o-mini"

    # Escalation webhook (Slack, n8n, Zendesk proxy, etc.)
    escalation_webhook_url: str = ""
    escalation_webhook_token: str = ""

    @property
    def auth_enabled(self) -> bool:
        return bool(self.dashboard_password or self.admin_api_key)

    @property
    def whatsapp_configured(self) -> bool:
        return bool(self.whatsapp_access_token and self.whatsapp_phone_number_id)

    @property
    def active_triage_provider(self) -> str:
        mode = self.triage_provider.strip().lower()
        if mode == "gemini" and self.gemini_api_key:
            return "gemini"
        if mode == "openai" and self.openai_api_key:
            return "openai"
        if mode == "rules":
            return "rules"
        if mode == "auto":
            if self.gemini_api_key:
                return "gemini"
            if self.openai_api_key:
                return "openai"
        return "rules"

    @classmethod
    def from_env(cls) -> Settings:
        return cls(
            app_env=os.getenv("APP_ENV", "development"),
            app_name=os.getenv("APP_NAME", "WhatsApp Triage Agent"),
            database_path=os.getenv("DATABASE_PATH", "data/triage.db"),
            triage_config_path=os.getenv("TRIAGE_CONFIG_PATH", "config/triage_rules.yaml"),
            auto_reply_enabled=_as_bool(os.getenv("AUTO_REPLY_ENABLED"), True),
            auto_resolve_confidence_threshold=float(
                os.getenv("AUTO_RESOLVE_CONFIDENCE_THRESHOLD", "0.80")
            ),
            send_whatsapp_replies=_as_bool(os.getenv("SEND_WHATSAPP_REPLIES"), False),
            dashboard_username=os.getenv("DASHBOARD_USERNAME", "admin"),
            dashboard_password=os.getenv("DASHBOARD_PASSWORD", ""),
            admin_api_key=os.getenv("ADMIN_API_KEY", ""),
            whatsapp_verify_token=os.getenv("WHATSAPP_VERIFY_TOKEN", "dev-verify-token"),
            whatsapp_app_secret=os.getenv("WHATSAPP_APP_SECRET", ""),
            whatsapp_access_token=os.getenv("WHATSAPP_ACCESS_TOKEN", ""),
            whatsapp_phone_number_id=os.getenv("WHATSAPP_PHONE_NUMBER_ID", ""),
            whatsapp_api_version=os.getenv("WHATSAPP_API_VERSION", "v21.0"),
            triage_provider=os.getenv("TRIAGE_PROVIDER", "auto"),
            gemini_api_key=os.getenv("GEMINI_API_KEY", ""),
            gemini_model=os.getenv("GEMINI_MODEL", "gemini-2.5-flash"),
            openai_api_key=os.getenv("OPENAI_API_KEY", ""),
            openai_base_url=os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/"),
            openai_model=os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
            escalation_webhook_url=os.getenv("ESCALATION_WEBHOOK_URL", ""),
            escalation_webhook_token=os.getenv("ESCALATION_WEBHOOK_TOKEN", ""),
        )
