"""FastAPI server exposing REST API, browser voice WebSocket, and Split-Screen Web UI."""
from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
import uuid

from fastapi import FastAPI, HTTPException, Request, Response, WebSocket
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app.config import AppSettings
from dialog.engine import MarinaDialogEngine
from dialog.llm_client import OpenAICompatibleExtractor
from skynet_domain.analytics import build_analytics_summary, export_analytics_csv, seed_demo_analytics
from skynet_domain.catalog import SkyNetCatalog
from skynet_domain.coverage import CoverageService
from skynet_domain.storage import SkyNetStorage
from voice_core.audio_dsp import AudioPhraseCache, BrowserOutboundDSP
from voice_core.call_recorder import is_valid_call_id, list_recorded_calls, load_recorded_call
from voice_core.smart_turn import SmartTurnV3Detector
from voice_core.stt_local import LocalOnnxSttEngine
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
    coverage = CoverageService(public_addresses_path=cfg.skynet_addresses_path)
    storage = SkyNetStorage(cfg.db_path)
    extractor = OpenAICompatibleExtractor(
        api_key=cfg.llm_api_key,
        base_url=cfg.llm_base_url,
        model=cfg.llm_model,
        service_tier=cfg.llm_service_tier,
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
    dict_locators = (
        [{"pronunciation_dictionary_id": cfg.elevenlabs_pronunciation_dict_id, "version_id": cfg.elevenlabs_pronunciation_dict_version}]
        if (cfg.elevenlabs_pronunciation_dict_id and cfg.elevenlabs_pronunciation_dict_version)
        else None
    )
    tts = ElevenLabsTTS(
        api_key=cfg.elevenlabs_api_key,
        voice_id=cfg.elevenlabs_voice_id,
        model_id=cfg.elevenlabs_model_id,
        fallback_model_id=cfg.elevenlabs_fallback_model_id,
        stability=cfg.elevenlabs_stability,
        similarity_boost=cfg.elevenlabs_similarity_boost,
        speed=cfg.elevenlabs_speed,
        stress_mode=cfg.elevenlabs_stress_mode,
        pronunciation_dictionary_locators=dict_locators,
    )
    stt_engine = LocalOnnxSttEngine(
        model_name=cfg.local_stt_model,
        quantization=cfg.local_stt_quantization,
        model_dir=cfg.local_stt_model_dir,
    )
    smart_turn = SmartTurnV3Detector(
        cfg.smart_turn_model_path,
        enabled=cfg.smart_turn_enabled,
    )
    call_logs_dir = cfg.db_path.parent / "call_logs"
    orchestrator = VoiceSessionOrchestrator(
        engine=engine,
        tts=tts,
        phrase_cache=AudioPhraseCache(),
        dsp=BrowserOutboundDSP(sample_rate=16000),
        stt_engine=stt_engine,
        smart_turn=smart_turn,
        tts_cache_dir=cfg.db_path.parent / "tts_cache",
        call_logs_dir=call_logs_dir,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        await orchestrator.startup(warmup_stt=(cfg.stt_provider == "local"))
        if tts.api_key:
            tts.start_keepalive_loop(60.0)
        if extractor.is_configured:
            try:
                await extractor.warmup()
            except Exception:
                pass
            extractor.start_keepalive_loop(60.0)
        try:
            yield
        finally:
            await orchestrator.shutdown()
            await extractor.aclose()

    app = FastAPI(title="Clodex SkyNet Voice Consultant", version="0.1.0", lifespan=lifespan)
    app.state.engine = engine
    app.state.storage = storage
    app.state.orchestrator = orchestrator

    if _STATIC_DIR.is_dir():
        app.mount("/static", StaticFiles(directory=str(_STATIC_DIR)), name="static")

    @app.middleware("http")
    async def static_no_cache_middleware(request: Request, call_next):
        response = await call_next(request)
        if request.url.path.startswith("/static/"):
            response.headers.setdefault("Cache-Control", "no-cache")
        return response

    @app.get("/")
    async def index():
        index_file = _STATIC_DIR / "index.html"
        if index_file.is_file():
            return FileResponse(index_file, headers={"Cache-Control": "no-store"})
        return {"service": "clodex-skynet-agent", "status": "ok"}

    @app.get("/classic")
    async def classic_index():
        classic_file = _STATIC_DIR / "classic.html"
        if classic_file.is_file():
            return FileResponse(classic_file, headers={"Cache-Control": "no-store"})
        raise HTTPException(status_code=404, detail="Classic UI not found")

    @app.get("/prev")
    async def prev_index():
        prev_file = _STATIC_DIR / "prev.html"
        if prev_file.is_file():
            return FileResponse(prev_file, headers={"Cache-Control": "no-store"})
        raise HTTPException(status_code=404, detail="Previous UI snapshot not found")

    @app.get("/health")
    async def health():
        return {
            "status": "ok",
            "voice_id": cfg.elevenlabs_voice_id,
            "tts_configured": bool(cfg.elevenlabs_api_key),
            "tts_model": cfg.elevenlabs_model_id,
            "tts_stress_mode": cfg.elevenlabs_stress_mode,
            "llm_configured": extractor.is_configured,
            "llm_provider": cfg.llm_provider,
            "llm_model": cfg.llm_model,
            "stt_provider": cfg.stt_provider,
            "stt_local_available": orchestrator.stt_engine.available,
            "stt_error": orchestrator.stt_engine.last_error,
            "smart_turn_mode": "onnx" if orchestrator.smart_turn.available else "heuristic_ru",
            "cached_phrases": len(orchestrator.phrase_cache),
            "coverage_source": coverage.source_summary,
            "coverage_public_records": coverage.public_record_count,
            "coverage_override_records": coverage.override_record_count,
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
        res = await engine.process_turn(req.session_id, req.text, deliver_immediately=True)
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

    @app.get("/api/calls")
    async def list_calls(limit: int = 20):
        return {"items": list_recorded_calls(call_logs_dir, limit=limit)}

    @app.get("/api/calls/{call_id}")
    async def get_call_detail(call_id: str):
        detail = load_recorded_call(call_logs_dir, call_id)
        if detail is None:
            raise HTTPException(status_code=404, detail="Call recording not found")
        return detail

    @app.get("/api/calls/{call_id}/audio")
    async def get_call_audio(call_id: str):
        if not is_valid_call_id(call_id):
            raise HTTPException(status_code=400, detail="Invalid call_id")
        cdir = call_logs_dir / call_id
        mp3_path = cdir / "call.mp3"
        if mp3_path.is_file():
            return FileResponse(mp3_path, media_type="audio/mpeg", filename=f"{call_id}.mp3")
        wav_path = cdir / "call.wav"
        if wav_path.is_file():
            return FileResponse(wav_path, media_type="audio/wav", filename=f"{call_id}.wav")
        raise HTTPException(status_code=404, detail="Call audio not found")

    _allowed_analytics_sources = {"all", "live", "arena_demo"}

    @app.get("/api/analytics/summary")
    async def analytics_summary(source: str = "all"):
        if source not in _allowed_analytics_sources:
            raise HTTPException(status_code=400, detail="Invalid source")
        return build_analytics_summary(storage, catalog, call_logs_dir, source=source)

    @app.get("/api/analytics/export.csv")
    async def analytics_export_csv(source: str = "all"):
        if source not in _allowed_analytics_sources:
            raise HTTPException(status_code=400, detail="Invalid source")
        csv_text = export_analytics_csv(storage, catalog, source=source)
        return Response(
            content=csv_text.encode("utf-8"),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="skynet-analytics.csv"'},
        )

    @app.post("/api/analytics/seed-demo")
    async def analytics_seed_demo():
        seeded = await seed_demo_analytics(storage, catalog, coverage, call_logs_dir=call_logs_dir)
        return seeded

    @app.delete("/api/analytics/demo")
    async def analytics_delete_demo():
        return {"deleted": storage.delete_demo_analytics()}

    @app.websocket("/ws/voice/{session_id}")
    async def voice_ws(websocket: WebSocket, session_id: str, caller_id: str = ""):
        await orchestrator.handle_websocket(session_id, websocket, caller_id=caller_id)

    return app


app = create_app()
