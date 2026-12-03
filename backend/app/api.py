"""HTTP API (FastAPI). NOTE: written in Phase 1 but not yet run - FastAPI was not
installable in the build workspace. Run it locally with:

    pip install -r requirements.txt
    uvicorn app.api:app --reload
"""
from __future__ import annotations

import os
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .assets import UploadError, save_upload
from .budget import BudgetExceeded, check_budget
from .config import basic_auth_ok, load_env_file
from .db import Database
from .edits import EditService
from .health import report as health_report
from .llm import get_writer
from .providers import ProviderError, VideoRequest, get_provider
from .providers.base import validate_request
from .routes import handle as handle_storyboard_route
from .storage import LocalStorage
from .storyboards import StoryboardService
from .timeline import TimelineError, parse_timeline
from .worker import Worker


class CreateJob(BaseModel):
    prompt: str = Field(min_length=1, max_length=2000)
    aspect_ratio: str = "9:16"
    # Optional: only providers with duration_control accept it (see GET /capabilities).
    duration_s: int | None = Field(default=None, ge=1, le=60)


class CreateRender(BaseModel):
    timeline: dict


def create_app() -> FastAPI:
    db = Database(os.environ.get("CLIPFORGE_DB", "clipforge.db"))
    storage = LocalStorage(os.environ.get("CLIPFORGE_STORAGE", "storage"))
    provider = get_provider()
    worker = Worker(db, provider, storage)
    writer = get_writer()
    storyboards = StoryboardService(db, storage, writer, provider)
    edits = EditService(db, writer)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        threading.Thread(target=worker.run_forever, daemon=True).start()
        yield

    app = FastAPI(title="ClipForge", lifespan=lifespan)

    @app.middleware("http")
    async def password_gate(request: Request, call_next):
        """Optional shared password for a public demo: CLIPFORGE_BASIC_AUTH=user:password (/health stays open)."""
        if request.url.path != "/health" and not basic_auth_ok(request.headers.get("authorization"),
                                                               os.environ.get("CLIPFORGE_BASIC_AUTH")):
            return Response("Authentication required", status_code=401,
                            headers={"WWW-Authenticate": 'Basic realm="ClipForge"'})
        return await call_next(request)

    cors = [o.strip() for o in os.environ.get("CLIPFORGE_CORS_ORIGINS", "").split(",") if o.strip()]
    if cors:   # added last = outermost, so preflight requests are answered before the password check
        app.add_middleware(CORSMiddleware, allow_origins=cors, allow_methods=["*"], allow_headers=["*"],
                           expose_headers=["Content-Range", "Accept-Ranges", "Content-Length"])

    @app.get("/health")
    def health():
        return health_report(db, storage.root, provider, writer,
                             password_protected=bool(os.environ.get("CLIPFORGE_BASIC_AUTH")))

    @app.post("/jobs", status_code=202)
    def create_job(body: CreateJob):
        try:  # reject what this provider cannot do before queueing anything
            validate_request(provider.capabilities, VideoRequest(
                prompt=body.prompt, aspect_ratio=body.aspect_ratio, duration_s=body.duration_s))
        except ProviderError as exc:
            raise HTTPException(422, str(exc)) from exc
        try:
            check_budget(db, provider.estimate_cost(VideoRequest(prompt=body.prompt, aspect_ratio=body.aspect_ratio,
                                                                 duration_s=body.duration_s)), time.time())
        except BudgetExceeded as exc:
            raise HTTPException(402, str(exc)) from exc
        settings = {"aspect_ratio": body.aspect_ratio}
        if body.duration_s is not None:
            settings["duration_s"] = body.duration_s
        job_id = db.create_job(provider=provider.name, model=provider.model, mode="text",
                               prompt=body.prompt, settings=settings)
        return {"id": job_id, "status": "queued"}

    @app.post("/renders", status_code=202)
    def create_render(body: CreateRender):
        """Standard mode: render a timeline with FFmpeg (no AI cost). Poll GET /jobs/{id}."""
        try:
            parse_timeline(body.timeline)
        except TimelineError as exc:
            raise HTTPException(422, str(exc)) from exc
        job_id = db.create_job(provider="ffmpeg", model="render-1", mode="render", prompt="",
                               settings={"timeline": body.timeline})
        return {"id": job_id, "status": "queued"}

    @app.post("/timelines/validate")
    def validate_timeline(body: CreateRender):
        """Live check for the editor: is this timeline valid, and how long will it be?"""
        try:
            tl = parse_timeline(body.timeline)
        except TimelineError as exc:
            return {"ok": False, "error": str(exc), "duration_s": None}
        return {"ok": True, "error": None, "duration_s": tl.estimated_duration()}

    @app.post("/assets", status_code=201)
    async def upload_asset(request: Request, name: str):
        """Upload a picture, video or audio file as the raw request body: POST /assets?name=photo.jpg"""
        try:
            return save_upload(db, storage, name, await request.body())
        except UploadError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.get("/assets")
    def list_assets():
        return db.list_assets("upload")

    @app.get("/assets/{asset_id}/file")
    def asset_file(asset_id: str):
        asset = db.get_asset(asset_id)
        if not asset:
            raise HTTPException(404, "asset not found")
        return FileResponse(storage.path_of(asset["storage_key"]))

    @app.get("/capabilities")
    def capabilities():
        caps = provider.capabilities
        return {"provider": provider.name, "model": provider.model, "modes": caps.modes,
                "aspect_ratios": caps.aspect_ratios, "duration_control": caps.duration_control,
                "duration_range_s": caps.duration_range_s, "typical_clip_s": caps.typical_clip_s}

    @app.get("/jobs")
    def list_jobs():
        return db.list_jobs()

    @app.get("/jobs/{job_id}")
    def get_job(job_id: str):
        job = db.get_job(job_id)
        if not job:
            raise HTTPException(404, "job not found")
        return {**job, "usage": db.usage_for_job(job_id)}

    @app.get("/jobs/{job_id}/video")
    def download(job_id: str):
        job = db.get_job(job_id)
        if not job or job["status"] != "done":
            raise HTTPException(404, "video not ready")
        asset = db.get_asset(job["asset_id"])
        return FileResponse(storage.path_of(asset["storage_key"]), media_type="video/mp4")  # supports seeking

    @app.api_route("/presets", methods=["GET"])
    @app.api_route("/edits", methods=["POST"])
    @app.api_route("/storyboards", methods=["GET", "POST"])
    @app.api_route("/storyboards/{rest:path}", methods=["GET", "POST", "PATCH", "DELETE"])
    async def storyboard_routes(request: Request):
        """Presets and storyboards. The routing table lives in routes.py (shared with devserver.py)."""
        try:
            body = await request.json() if request.method in ("POST", "PATCH") and await request.body() else {}
        except ValueError:
            raise HTTPException(422, "the request body must be JSON") from None
        result = handle_storyboard_route(storyboards, request.method, request.url.path, body, edits)
        if result is None:
            raise HTTPException(404, "not found")
        status, payload = result
        if status >= 400:
            raise HTTPException(status, payload["detail"])
        return JSONResponse(payload, status_code=status)

    app.mount("/editor", StaticFiles(directory=Path(__file__).parent / "static" / "editor", html=True),
              name="editor")

    @app.get("/", include_in_schema=False)
    def home():
        return RedirectResponse("/editor/")

    return app


load_env_file()          # so `uvicorn app.api:app` also reads backend/.env
app = create_app()
