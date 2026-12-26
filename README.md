<p align="center">
  <img src="assets/banner.jpg" alt="WhatsApp Triage Agent — AI-powered customer support routing, SLA escalation & human handoff" width="100%" />
</p>

<h1 align="center">WhatsApp Triage Customer Support Automation Agent</h1>

<p align="center">
  <a href="https://mohanbj50.github.io/whatsapp-triage-agent/"><img src="https://img.shields.io/badge/Live%20Demo-Try%20Interactive%20Simulator-0f7a53?style=for-the-badge" alt="Live Demo" /></a>
  <a href="https://github.com/Mohanbj50/whatsapp-triage-agent/actions/workflows/ci.yml"><img src="https://github.com/Mohanbj50/whatsapp-triage-agent/actions/workflows/ci.yml/badge.svg" alt="CI Tests" /></a>
  <img src="https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white" alt="Python 3.12" />
  <img src="https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white" alt="FastAPI" />
  <img src="https://img.shields.io/badge/Docker-Ready-2496ED?logo=docker&logoColor=white" alt="Docker Ready" />
  <img src="https://img.shields.io/badge/SQLite-WAL%20Mode-003B57?logo=sqlite&logoColor=white" alt="SQLite WAL" />
  <img src="https://img.shields.io/badge/n8n-Blueprints%20Included-EA4B71?logo=n8n&logoColor=white" alt="n8n Blueprints" />
</p>

> **Try it right now (no setup required):** [https://mohanbj50.github.io/whatsapp-triage-agent/](https://mohanbj50.github.io/whatsapp-triage-agent/) — interactive simulator mirroring the real rule-based classifier, entity extraction, queue routing, SLA timers, escalation alerts, and human agent handoff console.

A production-structured **FastAPI** automation agent that receives incoming **Meta WhatsApp Cloud API** messages, triages them with AI (**Google Gemini**, **OpenAI-compatible**, or a zero-dependency **deterministic rule-based fallback**), routes tickets to configurable queues with SLA targets, dispatches escalation webhooks (Slack / n8n / Zendesk), and includes a **protected web triage console & simulator**.

---

## Architecture

```mermaid
flowchart LR
    A["Customer on WhatsApp\n(or Simulator UI)"] --> B["Webhook Receiver\nHMAC SHA-256 + Dedupe"]
    B --> C["SQLite Thread Lookup\nActive Ticket & History"]
    C --> D{"AI Triage Engine"}
    D -->|GEMINI_API_KEY| E["Google Gemini\nStructured JSON"]
    D -->|OPENAI_API_KEY| F["OpenAI-Compatible\nStructured JSON"]
    D -->|Fallback / Offline| G["YAML Rule-Based\nClassifier"]
    E --> H["Routing & SLA Policy\n(config/triage_rules.yaml)"]
    F --> H
    G --> H
    H --> I["SQLite Persistence\nTickets, Messages, Events"]
    H --> J["WhatsApp Auto-Reply\n(Live or Dry-Run)"]
    H -->|Urgent / Angry / Security| K["Escalation Webhook\n(Slack / n8n / Zendesk)"]
    I --> L["Protected Triage Console\nBasic Auth / X-API-Key"]
```

---

## Engineering Highlights

| Concern | How It Is Handled |
| --- | --- |
| **Webhook Security** | Constant-time HMAC `X-Hub-Signature-256` verification (`app/whatsapp.py`) using `hmac.compare_digest` |
| **Idempotency** | `UNIQUE` constraint on `wa_message_id` prevents duplicate tickets when Meta retries webhook deliveries |
| **Resilient AI Pipeline** | Supports Gemini and OpenAI-compatible JSON outputs, with automatic fallback to deterministic rules so inbound customer messages are never dropped |
| **Config-as-Code** | Non-engineers edit `config/triage_rules.yaml` to change company tone, support hours, categories, queues, SLAs, keywords, and reply templates — zero Python edits required |
| **Conversation Threading** | Follow-up messages from the same customer merge into active `open`/`escalated` tickets while preserving prior entities (`order_id`, `email`, currency amounts like `₹4,999` / `$89.00`) |
| **Concurrency & Auditability** | Thread-safe SQLite repository in **WAL mode** with an immutable event timeline (`triaged`, `auto_replied`, `escalated`, `agent_replied`, `updated`) |
| **Dashboard Protection** | Constant-time **HTTP Basic Auth** and **`X-API-Key` / Bearer** auth (`app/security.py`), keeping `/api/health` and `/webhook` accessible |
| **Safe Local Dev & CI** | Runs end-to-end with zero API keys in `dry_run` + simulator mode; verified automatically on every push via GitHub Actions (`pytest` + YAML validation) |

---

## Quick Start (60 Seconds)

```bash
git clone https://github.com/Mohanbj50/whatsapp-triage-agent.git
cd whatsapp-triage-agent
cp .env.example .env

python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000
```

Runs immediately with **zero API keys** using the built-in simulator and rule-based engine.

### Run With Docker

```bash
docker build -t whatsapp-triage-agent .
docker run -p 8000:8000 \
  --env-file .env \
  -v $(pwd)/data:/app/data \
  whatsapp-triage-agent
```

### Deploy to Render

1. Connect this repository in Render using **New → Blueprint** (`render.yaml` is detected automatically).
2. Add your secrets (`GEMINI_API_KEY` or `OPENAI_API_KEY`, `WHATSAPP_APP_SECRET`, `WHATSAPP_ACCESS_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`, optional `ESCALATION_WEBHOOK_URL`).
3. Flip `SEND_WHATSAPP_REPLIES=true` and point Meta's webhook Callback URL to `https://<your-render-url>/webhook`.

> **Note:** `render.yaml` configures `plan: starter` with a persistent `1GB` disk at `/app/data` so SQLite survives restarts. For a free test run, create a manual Render Web Service on the Free tier (without a persistent disk) or expose your local server with `ngrok`.

---

## Customizing Business Rules (`config/triage_rules.yaml`)

Add or modify categories, queues, SLAs, keywords, and AI prompt tone in one YAML file:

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

Restart the server — the LLM system prompt, rule-based fallback, routing engine, and dashboard queue dropdown all update automatically.

---

## API Reference

| Method | Path | Auth | Purpose |
| --- | --- | --- | --- |
| `GET` | `/api/health` | Public | Health check, active AI provider, WhatsApp mode, auth status |
| `GET` | `/webhook` | Verify token | Meta webhook verification challenge |
| `POST` | `/webhook` | HMAC SHA-256 | Meta incoming WhatsApp messages |
| `GET` | `/` | Basic / API key | Triage console & simulator UI |
| `GET` | `/api/config` | Basic / API key | Active business profile, categories, queues, SLAs |
| `POST` | `/api/simulate` | Basic / API key | Simulate an inbound WhatsApp message locally |
| `GET` | `/api/stats` | Basic / API key | Aggregated ticket & auto-resolution metrics |
| `GET` | `/api/tickets` | Basic / API key | List and filter tickets |
| `GET` | `/api/tickets/{id}` | Basic / API key | Ticket detail, message thread, and audit events |
| `PATCH` | `/api/tickets/{id}` | Basic / API key | Update status, priority, category, or queue |
| `POST` | `/api/tickets/{id}/reply` | Basic / API key | Send a human agent reply (optionally resolve) |

---

## Running Tests

```bash
pytest -v
```

Automated suite (`tests/test_agent.py`) covers webhook verification, HMAC signature rejection/acceptance, duplicate message deduplication, interactive/media message parsing, multi-message threading, entity merging, Basic Auth / API key enforcement, custom YAML categories & SLAs, and stats aggregation.

---

## n8n Workflow Blueprints

Prefer visual low-code automation? Import either ready-to-use JSON workflow from [`n8n/`](n8n/README.md):

- **[`n8n/whatsapp_triage_workflow.json`](n8n/whatsapp_triage_workflow.json)** — **Standalone** WhatsApp → Gemini (with deterministic JS fallback) → Meta Auto-Reply → Slack Escalation workflow.
- **[`n8n/escalation_handler_workflow.json`](n8n/escalation_handler_workflow.json)** — **FastAPI companion** triggered via `ESCALATION_WEBHOOK_URL` that routes Urgent (15m SLA) vs standard alerts to Slack/CRM/Sheets.

See [n8n/README.md](n8n/README.md) for import instructions and environment variables.

---

## Project Structure

```text
whatsapp-triage-agent/
├── app/
│   ├── main.py             # FastAPI wiring, webhook & REST endpoints
│   ├── whatsapp.py         # Meta Cloud API parser, HMAC verifier & outbound client
│   ├── triage.py           # Gemini, OpenAI-compatible & rule-based triage engines
│   ├── router.py           # Queue routing, SLA policy & escalation webhook dispatcher
│   ├── database.py         # Thread-safe SQLite repository (WAL mode)
│   ├── business_config.py  # YAML business rules loader & dynamic LLM prompt builder
│   ├── security.py         # Constant-time Basic Auth & API key middleware
│   ├── models.py           # Pydantic schemas and enums
│   ├── config.py           # Typed environment settings
│   └── static/index.html   # Self-contained triage console & simulator UI
├── config/
│   └── triage_rules.yaml   # Customizable categories, queues, SLAs & prompt rules
├── n8n/
│   ├── whatsapp_triage_workflow.json     # Standalone n8n workflow blueprint
│   ├── escalation_handler_workflow.json  # FastAPI escalation companion workflow
│   └── README.md                         # n8n import & setup guide
├── docs/
│   └── index.html          # Public GitHub Pages interactive live demo
├── assets/
│   └── banner.jpg          # Repository social preview banner
├── tests/
│   └── test_agent.py       # Automated pytest test suite (8 tests)
├── .github/workflows/
│   └── ci.yml              # GitHub Actions CI (pytest + YAML/n8n validation)
├── Dockerfile
└── render.yaml
```
