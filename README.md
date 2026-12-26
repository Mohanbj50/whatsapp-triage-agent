# WhatsApp Triage Customer Support Automation Agent

A production-structured **FastAPI** automation agent that receives incoming WhatsApp messages (via Meta WhatsApp Business Cloud API), triages them with AI (**Google Gemini**, **OpenAI-compatible**, or a zero-dependency **deterministic rule-based fallback**), routes them to the right support queue with SLA targets, sends automated replies, dispatches escalation webhooks (Slack, Zendesk, Freshdesk, n8n), and includes a **web-based triage console & simulator**.

## Features

- **Meta WhatsApp Cloud API Webhook** (`GET /webhook` verification + `POST /webhook` inbound receiver)
  - Constant-time HMAC `X-Hub-Signature-256` signature verification
  - Duplicate message ID deduplication (safe for Meta webhook retries)
  - Handles text, interactive button/list replies, media captions, voice notes, and shared locations
  - Safe **dry-run mode** out of the box when WhatsApp credentials are unset
- **Modular Triage Engine** (`app/triage.py`)
  - Structured classification into: `account_security`, `billing`, `refund_return`, `order_status`, `technical`, `sales_inquiry`, `general`
  - Priority (`urgent`, `high`, `medium`, `low`), sentiment (`positive`, `neutral`, `frustrated`, `angry`), confidence score, entity extraction (`order_id`, `email`, `amount`), concise agent summary, and drafted WhatsApp reply
  - Supports **Gemini** (`GEMINI_API_KEY`), **OpenAI-compatible** (`OPENAI_API_KEY`), and automatic fallback to deterministic rules so messages are never dropped
- **Routing & Escalation Policy** (`app/router.py`)
  - Maps categories to queues (`trust-and-safety`, `billing`, `billing-returns`, `logistics`, `tech-support`, `sales`, `general-support`)
  - Assigns SLA targets (`urgent`: 15m, `high`: 60m, `medium`: 240m, `low`: 720m)
  - Auto-resolves routine FAQs when confidence meets threshold and no human handoff is needed
  - Sends Slack-compatible JSON payloads to `ESCALATION_WEBHOOK_URL` on escalations
- **Persistence** (`app/database.py`)
  - Thread-safe SQLite database (`data/triage.db`) in WAL mode
  - Groups follow-up messages into active customer tickets and preserves full conversation history + audit events
- **Triage Console & Simulator** (`GET /`)
  - Live KPI strip, searchable/filterable ticket queue, conversation thread, agent controls, and one-click sample message simulator

## Quick Start

```bash
cd whatsapp-triage-agent
cp .env.example .env
# Activate venv and run server
source .venv/bin/activate
uvicorn app.main:app --reload --port 8000
```

Open the console in your browser to simulate incoming WhatsApp messages immediately without any API keys.

## Running Tests

```bash
source .venv/bin/activate
pytest -v
```

## Connecting Real Services

Edit `.env`:

1. **Meta WhatsApp Cloud API**
   - Set `WHATSAPP_VERIFY_TOKEN`, `WHATSAPP_APP_SECRET`, `WHATSAPP_ACCESS_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`
   - Point Meta webhook callback URL (via HTTPS tunnel/deployment) to `https://<your-domain>/webhook`
   - Set `SEND_WHATSAPP_REPLIES=true` when ready to send live outbound WhatsApp messages
2. **LLM Triage**
   - Set `GEMINI_API_KEY` (default model `gemini-2.5-flash`) **or** `OPENAI_API_KEY` (default model `gpt-4o-mini`)
   - Leave `TRIAGE_PROVIDER=auto` (falls back automatically to rule-based classifier if LLM is unavailable)
3. **Escalation Webhook (Slack / n8n / Zendesk / Freshdesk)**
   - Set `ESCALATION_WEBHOOK_URL` (and optional `ESCALATION_WEBHOOK_TOKEN`)

## API Endpoints

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/` | Triage console & simulator UI |
| `GET` | `/api/health` | Engine mode, WhatsApp mode, and config status |
| `GET` | `/webhook` | Meta webhook verification challenge |
| `POST` | `/webhook` | Meta incoming WhatsApp messages |
| `POST` | `/api/simulate` | Simulate an inbound message locally |
| `GET` | `/api/stats` | Aggregated ticket & auto-resolution metrics |
| `GET` | `/api/tickets` | List/filter tickets |
| `GET` | `/api/tickets/{id}` | Ticket detail, messages, and audit timeline |
| `PATCH` | `/api/tickets/{id}` | Update status, priority, category, or queue |
| `POST` | `/api/tickets/{id}/reply` | Send a human agent reply (optionally resolve) |
