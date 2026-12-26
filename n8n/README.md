# n8n Workflow Blueprints

This folder contains two ready-to-import **n8n** workflows — no backend coding required to try the automation visually on the n8n canvas.

## 1. Standalone Workflow (`whatsapp_triage_workflow.json`)
Runs the full WhatsApp triage pipeline **directly inside n8n**:

```text
Meta Webhook (GET)  → Validate Verify Token → Respond Challenge
Meta Webhook (POST) → Parse WhatsApp Payload → Has Inbound Message?
                         ├── No  → 200 OK (ignored status event)
                         └── Yes → Gemini AI Triage (HTTP)
                                     → Normalize Triage & Route (with rule-based fallback)
                                     → Send WhatsApp Auto-Reply (Meta Cloud API)
                                     → Needs Escalation?
                                         ├── Yes → Slack Escalation Alert → 200 OK
                                         └── No  → 200 OK
```

### How to Import
1. Open **n8n** (Cloud or self-hosted via `docker run -it --rm -p 5678:5678 n8nio/n8n`).
2. Click **Workflows → Add Workflow → `⋮` menu → Import from File**.
3. Select `n8n/whatsapp_triage_workflow.json`.
4. Set these environment variables in n8n (or replace `$env.*` inside the nodes):
   - `WHATSAPP_VERIFY_TOKEN` — matches Meta webhook verify token
   - `WHATSAPP_PHONE_NUMBER_ID` — from Meta **WhatsApp → API Setup**
   - `WHATSAPP_ACCESS_TOKEN` — Meta Cloud API access token
   - `GEMINI_API_KEY` — from Google AI Studio *(optional: falls back automatically to deterministic rules if unset)*
   - `GEMINI_MODEL` — defaults to `gemini-2.5-flash`
   - `SLACK_WEBHOOK_URL` — incoming Slack webhook for escalated tickets
5. Activate the workflow and point Meta's webhook Callback URL to your n8n **Production URL** ending in `/webhook/whatsapp-triage`.

## 2. FastAPI Companion (`escalation_handler_workflow.json`)
Pairs the **Python/FastAPI backend** with **n8n** for downstream actions:
- FastAPI handles HMAC SHA-256 verification, SQLite threading, idempotency, and AI triage.
- When a ticket is escalated, set `ESCALATION_WEBHOOK_URL` in `.env` to this workflow's Production URL (`/webhook/triage-escalation`) and optionally `ESCALATION_WEBHOOK_TOKEN`.
- The n8n workflow validates the Bearer token, splits **Urgent (15m SLA)** alerts into `SLACK_URGENT_WEBHOOK_URL`, and routes standard escalations to `SLACK_WEBHOOK_URL`. You can easily attach Jira, Zendesk, Freshdesk, Gmail, or Google Sheets nodes after the Slack nodes.

## Security Note
In self-hosted n8n, remember to enable HTTPS and verify Meta's `X-Hub-Signature-256` header (or put the Python FastAPI backend in front, which already enforces constant-time HMAC verification and message deduplication).
