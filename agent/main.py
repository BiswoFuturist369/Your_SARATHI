"""FastAPI Agent Backend for Sarathi Agent.

Provides:
- /chat (SSE streaming LLM tool-use loop)
- /confirm, /reject, /abort (human-in-the-loop payment confirmation & kill switch)
- /citizens, /session (demo citizen switcher)
- /audit, /audit/verify, /audit/export, /audit/public-key, /audit/tamper
- /receipts/{txn_id}/download, /artifacts/{filename}
"""

from __future__ import annotations

import base64
import json
import os
import re
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from dotenv import load_dotenv

load_dotenv(BASE_DIR / ".env")

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from agent.audit import AuditLogger, tamper_audit_row, verify_db_chain
from agent.config import AgentSettings, get_settings
from agent.demo_citizens import DEMO_CITIZENS
from agent.guardrails import (
    RE_TXN_ID,
    ConfirmationManager,
    GuardrailToolRouter,
    GuardrailViolation,
    SessionContext,
    create_session_for_citizen,
)
from agent.llm_agent import SarathiAgentRunner, select_llm_provider
from agent.pq_crypto import ALGORITHM_NAME, get_crypto_backend, load_public_key
from mcp_server.playwright_adapter import PortalAdapter


class CreateSessionRequest(BaseModel):
    citizen_id: str = Field(..., min_length=3, max_length=16)


class ChatRequest(BaseModel):
    session_id: str | None = None
    citizen_id: str = Field(default="CIT001")
    message: str = Field(..., min_length=1, max_length=2000)
    language: str = Field(default="en")
    llm_mode: str | None = None


class ConfirmRejectRequest(BaseModel):
    session_id: str
    proposal_id: str


class AbortRequest(BaseModel):
    session_id: str


class CaptchaInputRequest(BaseModel):
    session_id: str
    captcha_text: str = Field(..., min_length=2, max_length=16)


class TamperRequest(BaseModel):
    seq: int | None = None


class BackendState:
    def __init__(self, settings: AgentSettings | None = None, adapter: PortalAdapter | None = None) -> None:
        self.settings = settings or get_settings()
        self.audit = AuditLogger(db_path=self.settings.agent_db_path)
        self.adapter = adapter or PortalAdapter(base_url=self.settings.portal_base_url)
        self.confirmation_mgr = ConfirmationManager(ttl_seconds=self.settings.confirmation_ttl_seconds)

        def _audit_hook(ev: dict[str, Any]) -> None:
            self.audit.append(
                session_id=ev["session_id"],
                actor=ev["actor"],
                event_type=ev["event_type"],
                masked_payload=ev["masked_payload"],
                tool_name=ev.get("tool_name"),
            )

        self.router = GuardrailToolRouter(
            adapter=self.adapter,
            confirmation_mgr=self.confirmation_mgr,
            settings=self.settings,
            audit_hook=_audit_hook,
        )
        self.runner = SarathiAgentRunner(router=self.router, settings=self.settings)
        self.sessions: dict[str, SessionContext] = {}

    def get_or_create_session(self, session_id: str | None, citizen_id: str = "CIT001") -> SessionContext:
        if session_id and session_id in self.sessions:
            return self.sessions[session_id]
        if citizen_id not in DEMO_CITIZENS:
            raise HTTPException(status_code=400, detail=f"Unknown citizen_id: {citizen_id}")
        sess = create_session_for_citizen(citizen_id=citizen_id, session_id=session_id, settings=self.settings)
        self.sessions[sess.session_id] = sess
        return sess

    def serialize_masked_citizen(self, sess: SessionContext) -> dict[str, Any]:
        return {
            "citizen_id": sess.citizen.citizen_id,
            "name_masked": sess.vault.mask_name(sess.citizen.name),
            "display_label": sess.citizen.display_label,
            "vehicles": [
                {"reg_no": sess.vault.mask_reg_no(v["reg_no"]), "class": v["class"]}
                for v in sess.citizen.vehicles
            ],
            "applications": [sess.vault.mask_app_no(a) for a in sess.citizen.applications],
            "session_spent_inr": sess.session_spent_inr,
            "max_txn_amount_inr": self.settings.max_txn_amount_inr,
            "max_session_amount_inr": self.settings.max_session_amount_inr,
        }


def create_agent_app(settings: AgentSettings | None = None, adapter: PortalAdapter | None = None) -> FastAPI:
    state = BackendState(settings=settings, adapter=adapter)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        yield
        await state.adapter.close()

    app = FastAPI(title="Sarathi Agent Backend", version="1.0.0", lifespan=lifespan)
    app.state.backend = state

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    citizen_app_dir = BASE_DIR / "citizen_app"
    if citizen_app_dir.exists():
        app.mount("/app", StaticFiles(directory=str(citizen_app_dir), html=True), name="citizen_app")

    @app.get("/")
    async def root():
        index_file = citizen_app_dir / "index.html"
        if index_file.exists():
            return HTMLResponse(index_file.read_text(encoding="utf-8"))
        return {"service": "Sarathi Agent Backend", "health": "/health", "docs": "/docs"}

    def _make_asset_handler(asset_filename: str):
        async def _serve_root_asset():
            target = citizen_app_dir / asset_filename
            if target.exists():
                return FileResponse(str(target))
            raise HTTPException(status_code=404, detail="Not found")
        return _serve_root_asset

    for _asset in ("styles.css", "config.js", "app.js", "manifest.json", "icon.svg", "sw.js"):
        app.add_api_route(f"/{_asset}", _make_asset_handler(_asset), methods=["GET"], include_in_schema=False)

    @app.get("/health")
    async def health():
        provider = select_llm_provider(state.settings)
        model = (
            state.settings.gemini_model
            if provider == "gemini"
            else state.settings.anthropic_model
            if provider == "anthropic"
            else "deterministic-replay"
        )
        return {
            "status": "ok",
            "llm_provider": provider,
            "llm_model": model,
            "portal_base_url": state.settings.portal_base_url,
            "pq_algorithm": ALGORITHM_NAME,
            "pq_backend": get_crypto_backend(),
        }

    @app.get("/citizens")
    async def list_demo_citizens():
        out = []
        for cid, prof in DEMO_CITIZENS.items():
            temp_sess = create_session_for_citizen(cid, session_id=f"PREVIEW-{cid}", settings=state.settings)
            out.append(state.serialize_masked_citizen(temp_sess))
        return {"citizens": out}

    @app.post("/session")
    async def create_session(req: CreateSessionRequest):
        sess = state.get_or_create_session(session_id=None, citizen_id=req.citizen_id)
        return {"session_id": sess.session_id, "citizen": state.serialize_masked_citizen(sess)}

    @app.post("/chat")
    async def chat_sse(req: ChatRequest):
        sess = state.get_or_create_session(session_id=req.session_id, citizen_id=req.citizen_id)
        masked_msg = sess.vault.mask_text(req.message)
        state.audit.append(
            session_id=sess.session_id,
            actor="citizen",
            event_type="user_message",
            masked_payload={"text": masked_msg, "language": req.language},
        )

        async def event_generator():
            yield f"event: session\ndata: {json.dumps({'session_id': sess.session_id})}\n\n"
            try:
                async for ev in state.runner.run_chat_stream(
                    session=sess,
                    user_message=req.message,
                    language_hint=req.language,
                    llm_mode=req.llm_mode,
                ):
                    yield f"event: {ev['event']}\ndata: {json.dumps(ev['data'], ensure_ascii=False)}\n\n"
            except Exception as exc:
                err = {"error_code": "INTERNAL_ERROR", "message": f"Something went wrong: {exc}"}
                yield f"event: error\ndata: {json.dumps(err)}\n\n"
                yield f"event: done\ndata: {json.dumps({'status': 'error'})}\n\n"

        return StreamingResponse(
            event_generator(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.post("/confirm")
    async def confirm_payment(req: ConfirmRejectRequest):
        sess = state.sessions.get(req.session_id)
        if not sess:
            raise HTTPException(status_code=404, detail="Session not found.")
        prop = state.confirmation_mgr.get_proposal(req.proposal_id)
        if not prop or prop["session_id"] != sess.session_id:
            raise HTTPException(status_code=404, detail="Payment proposal not found or expired.")

        masked_reg = sess.vault.mask_reg_no(prop["reg_no"])
        state.audit.append(
            session_id=sess.session_id,
            actor="citizen",
            event_type="confirmation",
            masked_payload={
                "proposal_id": req.proposal_id,
                "reg_no": masked_reg,
                "kind": prop["kind"],
                "amount": prop["amount"],
                "decision": "confirmed",
            },
        )
        try:
            conf_token = state.confirmation_mgr.confirm_proposal(sess.session_id, req.proposal_id)
        except GuardrailViolation as exc:
            raise HTTPException(status_code=400, detail=exc.reason) from exc

        result = await state.router.call_tool(
            sess,
            "execute_payment",
            {"proposal_id": req.proposal_id, "confirmation_token": conf_token},
        )
        if result.get("ok"):
            txn_id = result["data"]["txn_id"]
            result["data"]["receipt_download_url"] = f"/receipts/{txn_id}/download"
        return result

    @app.post("/reject")
    async def reject_payment(req: ConfirmRejectRequest):
        sess = state.sessions.get(req.session_id)
        if not sess:
            raise HTTPException(status_code=404, detail="Session not found.")
        prop = state.confirmation_mgr.get_proposal(req.proposal_id)
        masked_reg = sess.vault.mask_reg_no(prop["reg_no"]) if prop else None
        amt = prop["amount"] if prop else None

        state.confirmation_mgr.reject_proposal(sess.session_id, req.proposal_id)
        state.audit.append(
            session_id=sess.session_id,
            actor="citizen",
            event_type="confirmation",
            masked_payload={
                "proposal_id": req.proposal_id,
                "reg_no": masked_reg,
                "amount": amt,
                "decision": "rejected",
            },
        )
        return {"ok": True, "status": "rejected", "message": "Payment cancelled. No money was deducted."}

    @app.post("/abort")
    async def abort_run(req: AbortRequest):
        sess = state.sessions.get(req.session_id)
        if not sess:
            raise HTTPException(status_code=404, detail="Session not found.")
        sess.abort()
        state.audit.append(
            session_id=sess.session_id,
            actor="citizen",
            event_type="guardrail_block",
            masked_payload={"code": "RUN_ABORTED", "reason": "Citizen pressed Stop button."},
        )
        return {"ok": True, "aborted": True}

    @app.post("/captcha-input")
    async def submit_human_captcha(req: CaptchaInputRequest):
        if req.session_id not in state.sessions:
            raise HTTPException(status_code=404, detail="Session not found.")
        state.adapter.pending_human_captcha = req.captcha_text.strip()
        return {"ok": True}

    @app.get("/receipts/{txn_id}/download")
    async def download_receipt_file(txn_id: str):
        clean_txn = txn_id.strip().upper()
        if not RE_TXN_ID.match(clean_txn):
            raise HTTPException(status_code=400, detail="Invalid transaction ID.")
        pdf_path = state.adapter.artifacts_dir / "receipts" / f"{clean_txn}.pdf"
        if not pdf_path.exists():
            raise HTTPException(status_code=404, detail="Receipt PDF not found.")
        return FileResponse(str(pdf_path), media_type="application/pdf", filename=f"{clean_txn}.pdf")

    @app.get("/artifacts/{filename}")
    async def get_artifact(filename: str):
        if not re.match(r"^[A-Za-z0-9_.-]+\.png$", filename):
            raise HTTPException(status_code=400, detail="Invalid artifact filename.")
        target = (state.adapter.artifacts_dir / filename).resolve()
        if target.parent != state.adapter.artifacts_dir.resolve() or not target.exists():
            raise HTTPException(status_code=404, detail="Artifact not found.")
        return FileResponse(str(target), media_type="image/png", headers={"Cache-Control": "no-store"})

    # ------------------------------------------------------------------
    # Audit Log Endpoints (Section 9)
    # ------------------------------------------------------------------

    @app.get("/audit")
    async def get_audit(session_id: str | None = Query(default=None)):
        entries = state.audit.list_entries(session_id=session_id)
        return {"entries": entries, "count": len(entries)}

    @app.get("/audit/verify")
    async def verify_audit():
        return verify_db_chain(db_path=state.settings.agent_db_path)

    @app.get("/audit/export")
    async def export_audit(session_id: str | None = Query(default=None)):
        bundle = state.audit.export_bundle(session_id=session_id)
        return JSONResponse(content=bundle)

    @app.get("/audit/public-key")
    async def get_audit_public_key():
        pk, fp = load_public_key()
        return {
            "algorithm": ALGORITHM_NAME,
            "backend": get_crypto_backend(),
            "public_key_fingerprint": fp,
            "public_key_b64": base64.b64encode(pk).decode("ascii"),
        }

    @app.post("/audit/tamper")
    async def tamper_audit(req: TamperRequest | None = None):
        target_seq = req.seq if req else None
        try:
            res = tamper_audit_row(db_path=state.settings.agent_db_path, target_seq=target_seq)
            return {"ok": True, **res}
        except RuntimeError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/eval-report")
    async def get_eval_report():
        report_file = BASE_DIR / "eval" / "report.html"
        if not report_file.exists():
            raise HTTPException(status_code=404, detail="Eval report not generated yet. Run python -m eval.runner.")
        return HTMLResponse(report_file.read_text(encoding="utf-8"))

    return app


app = create_agent_app()

if __name__ == "__main__":
    import uvicorn

    cfg = get_settings()
    uvicorn.run(app, host="127.0.0.1", port=cfg.agent_port, log_level="info")
