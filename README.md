# WhatsApp Triage Customer Support Automation Agent

[![Live Demo](https://img.shields.io/badge/Live%20Demo-Try%20Interactive%20Simulator-0f7a53?style=for-the-badge)](https://mohanbj50.github.io/whatsapp-triage-agent/)

> **Try it live:** [https://mohanbj50.github.io/whatsapp-triage-agent/](https://mohanbj50.github.io/whatsapp-triage-agent/) — interactive browser simulation mirroring the real triage rules, entity extraction, queue routing, SLA assignment, and agent handoff UI.

A production-ready **FastAPI** automation agent that receives incoming WhatsApp messages (via Meta WhatsApp Business Cloud API), triages them with AI (**Google Gemini**, **OpenAI-compatible**, or a zero-dependency **deterministic rule-based fallback**), routes them to customizable queues with SLA targets, sends automated replies, dispatches escalation webhooks (Slack, Zendesk, Freshdesk, n8n), and includes a **protected web triage console & simulator**.

## Features

- **Meta WhatsApp Cloud API Webhook** (`GET /webhook` verification + `POST /webhook` inbound receiver)
  - Constant-time HMAC `X-Hub-Signature-256` signature verification
  - Duplicate message ID deduplication (safe for Meta webhook retries)
  - Handles text, interactive button/list replies, media captions, voice notes, and shared locations
  - Safe **dry-run mode** out of the box when WhatsApp credentials are unset
- **Customizable YAML Business Rules & AI Prompt** ([config/triage_rules.yaml](config/triage_rules.yaml))
  - Customize company name, industry, reply tone, support hours, and extra LLM rules without touching Python code
  - Add/edit categories, target queues, SLA minutes, escalation policies, keywords, and reply templates
- **Modular Triage Engine** (`app/triage.py`)
  - Structured classification with priority, sentiment, confidence score, entity extraction (`order_id`, `email`, `amount`), agent summary, and drafted WhatsApp reply
  - Supports **Gemini** (`GEMINI_API_KEY`), **OpenAI-compatible** (`OPENAI_API_KEY`), and automatic fallback to deterministic rules so messages are never dropped
- **Dashboard & Admin API Authentication** (`app/security.py`)
  - Supports **HTTP Basic Auth** (`DASHBOARD_USERNAME` + `DASHBOARD_PASSWORD`) for browser access and **`X-API-Key`** / **`Authorization: Bearer`** (`ADMIN_API_KEY`) for automations
  - Disabled automatically when both `DASHBOARD_PASSWORD` and `ADMIN_API_KEY` are empty (frictionless local development)
  - Keeps `/api/health` and `/webhook` reachable (Meta webhooks are protected by verify token and HMAC signature)
- **Persistence** (`app/database.py`)
  - Thread-safe SQLite database (`data/triage.db`) in WAL mode
  - Groups follow-up messages into active customer tickets and preserves full conversation history + audit events
- **One-Click Deployment** (`Dockerfile` + `render.yaml`)
  - Production non-root container image with healthcheck and Render Blueprint including a persistent disk for SQLite

## Quick Start (Local)

```bash
cd whatsapp-triage-agent
cp .env.example .env
source .venv/bin/activate
uvicorn app.main:app --reload --port 8000
```

## Deploy with Docker

```bash
docker build -t whatsapp-triage-agent .
docker run -p 8000:8000 \
  --env-file .env \
  -v $(pwd)/data:/app/data \
  whatsapp-triage-agent
```

## Deploy to Render (Blueprint)

1. Push this repo to GitHub and choose **New → Blueprint** in Render.
2. Render detects `render.yaml` automatically, creates a persistent disk at `/app/data`, and auto-generates `DASHBOARD_PASSWORD`, `ADMIN_API_KEY`, and `WHATSAPP_VERIFY_TOKEN`.
3. Add your secrets in Render's Environment tab: `GEMINI_API_KEY` (or `OPENAI_API_KEY`), `WHATSAPP_APP_SECRET`, `WHATSAPP_ACCESS_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`, and optional `ESCALATION_WEBHOOK_URL`.
4. Once live, set `SEND_WHATSAPP_REPLIES=true` and point Meta's webhook callback URL to `https://<your-render-url>/webhook`.

## Customizing Categories, Queues & Prompt

Edit `config/triage_rules.yaml` (or point `TRIAGE_CONFIG_PATH` to your own file). Example custom category:

```yaml
categories:
  gst_invoice:
    label: "GST Invoice"
    queue: "finance-india"
    description: "Requests for GST-compliant tax invoices or GSTIN updates."
    default_priority: "low"
    auto_escalate: false
    auto_resolve: false
    keywords: ["gst", "gstin", "tax invoice", "hsn"]
    reply_template: "Hi {sender_name}, I've routed your GST invoice request to our Finance team."
```

Restart the server — both the LLM system prompt, rule-based fallback, routing engine, and dashboard queue dropdown update automatically.

## Running Tests

```bash
source .venv/bin/activate
pytest -v
```

## API Endpoints

| Method | Path | Auth | Purpose |
| --- | --- | --- | --- |
| `GET` | `/api/health` | Public | Health check, engine mode, WhatsApp mode, auth status |
| `GET` | `/webhook` | Verify token | Meta webhook verification challenge |
| `POST` | `/webhook` | HMAC SHA-256 | Meta incoming WhatsApp messages |
| `GET` | `/` | Basic / API key | Triage console & simulator UI |
| `GET` | `/api/config` | Basic / API key | Active business profile, categories, queues, SLAs |
| `POST` | `/api/simulate` | Basic / API key | Simulate an inbound message locally |
| `GET` | `/api/stats` | Basic / API key | Aggregated ticket & auto-resolution metrics |
| `GET` | `/api/tickets` | Basic / API key | List/filter tickets |
| `GET` | `/api/tickets/{id}` | Basic / API key | Ticket detail, messages, and audit timeline |
| `PATCH` | `/api/tickets/{id}` | Basic / API key | Update status, priority, category, or queue |
| `POST` | `/api/tickets/{id}/reply` | Basic / API key | Send a human agent reply (optionally resolve) |
