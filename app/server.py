"""FastAPI server exposing REST API, browser voice WebSocket, and Split-Screen Web UI."""
from __future__ import annotations

from pathlib import Path
import uuid

from fastapi import FastAPI, HTTPException, WebSocket
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app.config import AppSettings
from dialog.engine import MarinaDialogEngine
from dialog.llm_client import OpenAICompatibleExtractor
from skynet_domain.catalog import SkyNetCatalog
from skynet_domain.coverage import CoverageService
from skynet_domain.storage import SkyNetStorage
from voice_core.audio_dsp import AudioPhraseCache, BrowserOutboundDSP
from voice_core.tts_elevenlabs import ElevenLabsTTS
from voice_core.ws_bridge import VoiceSessionOrchestrator

_STATIC_DIR = Path(__file__).resolve().parent.parent / "web_ui" / "static"


class StartChatRequest(BaseModel):
    session_id: str | None = None
    caller_id: str = ""


class ChatTurnRequest(BaseModel):
    session_id: str
    text: str


class AddressCheckRequest(BaseModel):
    address: str


def create_app(settings: AppSettings | None = None) -> FastAPI:
    cfg = settings or AppSettings.from_env()
    catalog = SkyNetCatalog()
    coverage = CoverageService()
    storage = SkyNetStorage(cfg.db_path)
    extractor = OpenAICompatibleExtractor(
        api_key=cfg.llm_api_key,
        base_url=cfg.llm_base_url,
        model=cfg.llm_model,
        fallback_api_key=cfg.llm_fallback_api_key,
        fallback_base_url=cfg.llm_fallback_base_url,
        fallback_model=cfg.llm_fallback_model,
    )
    engine = MarinaDialogEngine(
        catalog=catalog,
        coverage=coverage,
        storage=storage,
        extractor=extractor,
    )
    tts = ElevenLabsTTS(
        api_key=cfg.elevenlabs_api_key,
        voice_id=cfg.elevenlabs_voice_id,
        model_id=cfg.elevenlabs_model_id,
    )
    orchestrator = VoiceSessionOrchestrator(
        engine=engine,
        tts=tts,
        phrase_cache=AudioPhraseCache(),
        dsp=BrowserOutboundDSP(sample_rate=16000),
    )

    app = FastAPI(title="Clodex SkyNet Voice Consultant", version="0.1.0")
    app.state.engine = engine
    app.state.storage = storage
    app.state.orchestrator = orchestrator

    if _STATIC_DIR.is_dir():
        app.mount("/static", StaticFiles(directory=str(_STATIC_DIR)), name="static")

    @app.get("/")
    async def index():
        index_file = _STATIC_DIR / "index.html"
        if index_file.is_file():
            return FileResponse(index_file)
        return {"service": "clodex-skynet-agent", "status": "ok"}

    @app.get("/health")
    async def health():
        return {
            "status": "ok",
            "voice_id": cfg.elevenlabs_voice_id,
            "tts_configured": bool(cfg.elevenlabs_api_key),
            "llm_configured": bool(cfg.llm_api_key),
            "llm_provider": cfg.llm_provider,
            "stt_provider": cfg.stt_provider,
        }

    @app.get("/api/catalog")
    async def get_catalog():
        return {
            "verified_at": catalog.verified_at,
            "tariffs": catalog.list_tariffs(),
            "equipment": catalog.list_equipment(),
        }

    @app.post("/api/coverage/check")
    async def check_coverage(req: AddressCheckRequest):
        addr, cov = coverage.check_address(req.address)
        return {"address": addr.model_dump(), "coverage": cov.model_dump()}

    @app.post("/api/chat/start")
    async def chat_start(req: StartChatRequest):
        sid = req.session_id or uuid.uuid4().hex[:12]
        res = await engine.start_session(sid, caller_id=req.caller_id)
        return res.model_dump()

    @app.post("/api/chat/turn")
    async def chat_turn(req: ChatTurnRequest):
        res = await engine.process_turn(req.session_id, req.text)
        return res.model_dump()

    @app.post("/api/sessions/{session_id}/simulate-drop")
    async def simulate_drop(session_id: str):
        await engine.simulate_drop(session_id)
        return {"session_id": session_id, "checkpoint_saved": True}

    @app.get("/api/tickets")
    async def list_tickets(limit: int = 50):
        return {"items": [t.model_dump() for t in storage.list_tickets(limit=limit)]}

    @app.get("/api/tickets/{ticket_id}")
    async def get_ticket(ticket_id: str):
        item = storage.get_ticket(ticket_id)
        if item is None:
            raise HTTPException(status_code=404, detail="Ticket not found")
        return item.model_dump()

    @app.websocket("/ws/voice/{session_id}")
    async def voice_ws(websocket: WebSocket, session_id: str, caller_id: str = ""):
        await orchestrator.handle_websocket(session_id, websocket, caller_id=caller_id)

    return app


app = create_app()
