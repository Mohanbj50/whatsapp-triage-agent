from __future__ import annotations

import logging
import uuid
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from app.config import Settings
from app.database import TriageDatabase
from app.models import (
    IncomingMessage,
    MessageDirection,
    ReplyRequest,
    SimulateMessageRequest,
    TicketUpdateRequest,
)
from app.router import EscalationDispatcher, compute_routing_decision
from app.triage import TriageEngine
from app.whatsapp import WhatsAppClient, parse_meta_webhook, verify_webhook_signature

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)
logger = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).parent / "static"


def create_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or Settings.from_env()
    db = TriageDatabase(cfg.database_path)
    triage_engine = TriageEngine(cfg)
    whatsapp_client = WhatsAppClient(cfg)
    escalation_dispatcher = EscalationDispatcher(cfg)

    app = FastAPI(title=cfg.app_name, version="1.0.0")
    app.state.settings = cfg
    app.state.db = db
    app.state.triage_engine = triage_engine
    app.state.whatsapp_client = whatsapp_client
    app.state.escalation_dispatcher = escalation_dispatcher

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    async def process_incoming_message(incoming: IncomingMessage) -> dict[str, Any]:
        # Deduplicate retried Meta webhook deliveries
        if db.message_exists(incoming.message_id):
            logger.info("Skipping duplicate WhatsApp message_id=%s", incoming.message_id)
            return {"status": "duplicate", "message_id": incoming.message_id}

        existing = db.find_active_ticket(incoming.sender_wa_id)
        history = db.get_recent_messages(existing["id"], limit=6) if existing else None

        triage_result = await triage_engine.triage(
            incoming.text,
            sender_name=incoming.sender_name,
            history=history,
        )
        routing = compute_routing_decision(triage_result, cfg)

        ticket = db.upsert_ticket_from_triage(
            incoming=incoming,
            triage=triage_result,
            routing=routing,
            existing_ticket_id=existing["id"] if existing else None,
        )

        # Mark inbound message read (no-op in dry-run)
        await whatsapp_client.mark_as_read(incoming.message_id)

        delivery: dict[str, Any] | None = None
        if routing.should_auto_reply:
            delivery = await whatsapp_client.send_text_message(
                incoming.sender_wa_id,
                routing.reply_text,
            )
            db.add_message(
                ticket_id=ticket["id"],
                direction=MessageDirection.OUTBOUND,
                body=routing.reply_text,
                sender_label="Triage Bot",
                metadata={
                    "auto_reply": True,
                    "delivery_mode": delivery.get("mode", "dry_run"),
                },
            )
            db.add_event(
                ticket["id"],
                "auto_replied",
                f"Sent automated reply ({delivery.get('mode', 'dry_run')})",
            )

        escalation_result: dict[str, Any] | None = None
        if routing.should_escalate:
            escalation_result = await escalation_dispatcher.dispatch(ticket, triage_result, routing)
            db.add_event(
                ticket["id"],
                "escalated",
                f"Escalated to {routing.queue}: {routing.escalation_reason} ({escalation_result.get('mode')})",
            )

        return {
            "status": "processed",
            "ticket_id": ticket["id"],
            "ticket": db.get_ticket(ticket["id"]),
            "triage": triage_result.model_dump(),
            "routing": routing.model_dump(),
            "delivery": delivery,
            "escalation": escalation_result,
        }

    # --- Dashboard ---
    @app.get("/", include_in_schema=False)
    async def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    # --- Health & Config Status ---
    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "app_name": cfg.app_name,
            "active_triage_provider": cfg.active_triage_provider,
            "whatsapp_mode": (
                "live" if (cfg.whatsapp_configured and cfg.send_whatsapp_replies) else "dry_run"
            ),
            "escalation_webhook_configured": bool(cfg.escalation_webhook_url),
            "auto_reply_enabled": cfg.auto_reply_enabled,
        }

    # --- Meta WhatsApp Cloud API Webhook ---
    @app.get("/webhook")
    async def verify_webhook(
        hub_mode: str | None = Query(default=None, alias="hub.mode"),
        hub_verify_token: str | None = Query(default=None, alias="hub.verify_token"),
        hub_challenge: str | None = Query(default=None, alias="hub.challenge"),
    ) -> Response:
        if hub_mode == "subscribe" and hub_verify_token == cfg.whatsapp_verify_token:
            logger.info("WhatsApp webhook verified successfully")
            return PlainTextResponse(content=hub_challenge or "", status_code=200)
        raise HTTPException(status_code=403, detail="Webhook verification failed")

    @app.post("/webhook")
    async def receive_webhook(request: Request) -> dict[str, Any]:
        raw_body = await request.body()
        signature = request.headers.get("X-Hub-Signature-256")
        if not verify_webhook_signature(raw_body, signature, cfg.whatsapp_app_secret):
            raise HTTPException(status_code=401, detail="Invalid webhook signature")

        payload = await request.json()
        incoming_messages = parse_meta_webhook(payload)
        results = []
        for msg in incoming_messages:
            results.append(await process_incoming_message(msg))
        return {"received": len(incoming_messages), "results": results}

    # --- Simulator API (test without Meta credentials) ---
    @app.post("/api/simulate")
    async def simulate_message(req: SimulateMessageRequest) -> dict[str, Any]:
        incoming = IncomingMessage(
            message_id=f"sim_{uuid.uuid4().hex}",
            sender_wa_id=req.sender_wa_id.strip(),
            sender_name=req.sender_name.strip(),
            text=req.text.strip(),
            message_type="text",
        )
        return await process_incoming_message(incoming)

    # --- Ticket Management API ---
    @app.get("/api/stats")
    async def get_stats() -> dict[str, Any]:
        return db.get_stats()

    @app.get("/api/tickets")
    async def list_tickets(
        status: str | None = None,
        priority: str | None = None,
        queue: str | None = None,
        category: str | None = None,
        search: str | None = None,
        limit: int = Query(default=100, ge=1, le=500),
    ) -> dict[str, Any]:
        items = db.list_tickets(
            status=status or None,
            priority=priority or None,
            queue=queue or None,
            category=category or None,
            search=search or None,
            limit=limit,
        )
        return {"tickets": items, "count": len(items)}

    @app.get("/api/tickets/{ticket_id}")
    async def get_ticket(ticket_id: int) -> dict[str, Any]:
        ticket = db.get_ticket(ticket_id)
        if not ticket:
            raise HTTPException(status_code=404, detail="Ticket not found")
        return ticket

    @app.patch("/api/tickets/{ticket_id}")
    async def update_ticket(ticket_id: int, req: TicketUpdateRequest) -> dict[str, Any]:
        updates = {
            "status": req.status.value if req.status else None,
            "priority": req.priority.value if req.priority else None,
            "assigned_queue": req.assigned_queue,
            "category": req.category.value if req.category else None,
        }
        updated = db.update_ticket(ticket_id, updates)
        if not updated:
            raise HTTPException(status_code=404, detail="Ticket not found")
        return db.get_ticket(ticket_id)  # type: ignore[return-value]

    @app.post("/api/tickets/{ticket_id}/reply")
    async def reply_to_ticket(ticket_id: int, req: ReplyRequest) -> dict[str, Any]:
        ticket = db.get_ticket(ticket_id)
        if not ticket:
            raise HTTPException(status_code=404, detail="Ticket not found")

        delivery = await whatsapp_client.send_text_message(
            ticket["sender_wa_id"],
            req.text.strip(),
        )
        msg = db.add_message(
            ticket_id=ticket_id,
            direction=MessageDirection.OUTBOUND,
            body=req.text.strip(),
            sender_label="Support Agent",
            metadata={"auto_reply": False, "delivery_mode": delivery.get("mode", "dry_run")},
        )
        db.add_event(
            ticket_id,
            "agent_replied",
            f"Human agent sent reply ({delivery.get('mode', 'dry_run')})",
        )
        if req.resolve_ticket:
            db.update_ticket(ticket_id, {"status": "resolved"})

        return {
            "message": msg,
            "delivery": delivery,
            "ticket": db.get_ticket(ticket_id),
        }

    return app


app = create_app()
