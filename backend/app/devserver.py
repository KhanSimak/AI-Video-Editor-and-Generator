"""Zero-install server for the editor: Python standard library only (no FastAPI needed).

Serves the same routes as app/api.py (same core code: timeline validation, uploads, worker,
render engine), so the editor can be tried - and browser-tested - on a machine with only
Python and ffmpeg. For production use app/api.py (FastAPI).

    python -m app.devserver --port 8000 --storage storage
"""
from __future__ import annotations

import argparse
import json
import mimetypes
import os
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .assets import UploadError, save_upload
from .config import basic_auth_ok, cors_origin, load_env_file
from .db import Database
from .edits import EditService
from .health import report as health_report
from .llm import get_writer
from .providers import get_provider
from .routes import handle as handle_storyboard_route
from .storage import LocalStorage
from .storyboards import StoryboardService
from .timeline import TimelineError, parse_timeline
from .worker import Worker

STATIC = Path(__file__).parent / "static" / "editor"


def make_server(port: int, storage_dir: str, db_path: str = ":memory:", host: str = "127.0.0.1",
                run_worker: bool = True, basic_auth: str | None = None) -> tuple[ThreadingHTTPServer, Worker]:
    auth = basic_auth if basic_auth is not None else os.environ.get("CLIPFORGE_BASIC_AUTH")
    db, storage = Database(db_path), LocalStorage(storage_dir)
    provider = get_provider()
    worker = Worker(db, provider, storage)
    writer = get_writer()
    storyboards = StoryboardService(db, storage, writer, provider)
    edits = EditService(db, writer)

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def end_headers(self):
            allowed = cors_origin(self.headers.get("Origin"), os.environ.get("CLIPFORGE_CORS_ORIGINS"))
            if allowed:
                self.send_header("Access-Control-Allow-Origin", allowed)
                self.send_header("Vary", "Origin")
                self.send_header("Access-Control-Expose-Headers", "Content-Range, Accept-Ranges, Content-Length")
            super().end_headers()

        def do_OPTIONS(self):                       # CORS preflight: never needs the password
            self.send_response(204)
            self.send_header("Access-Control-Allow-Methods", "GET, POST, PATCH, DELETE, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")
            self.send_header("Access-Control-Max-Age", "600")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *a):  # quiet
            pass

        # -- helpers
        def json(self, code, obj):
            body = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def body(self) -> bytes:
            return self.rfile.read(int(self.headers.get("Content-Length") or 0))

        def file(self, path: Path, ctype: str | None = None):
            if not path.is_file():
                return self.json(404, {"detail": "not found"})
            size = path.stat().st_size
            start, end, code = 0, size - 1, 200
            m = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("Range", ""))
            if m and (m.group(1) or m.group(2)):
                if m.group(1):
                    start = int(m.group(1))
                    end = int(m.group(2)) if m.group(2) else size - 1
                else:
                    start = max(0, size - int(m.group(2)))
                end = min(end, size - 1)
                code = 206
            self.send_response(code)
            self.send_header("Content-Type", ctype or mimetypes.guess_type(path.name)[0] or "application/octet-stream")
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(end - start + 1))
            if code == 206:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.end_headers()
            with open(path, "rb") as f:
                f.seek(start)
                left = end - start + 1
                while left > 0:
                    chunk = f.read(min(65536, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)

        def authorized(self) -> bool:
            """Optional shared password (CLIPFORGE_BASIC_AUTH=user:password); /health stays open."""
            if urlparse(self.path).path == "/health" or basic_auth_ok(self.headers.get("Authorization"), auth):
                return True
            body = b"Authentication required"
            self.send_response(401)
            self.send_header("WWW-Authenticate", 'Basic realm="ClipForge"')
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)
            self.close_connection = True
            return False

        def storyboard_route(self, method: str) -> bool:
            path = urlparse(self.path).path
            if not (path in ("/presets", "/edits") or path.startswith("/storyboards")):
                return False
            raw = self.body() if method in ("POST", "PATCH") else b""
            try:
                body = json.loads(raw) if raw else {}
            except ValueError:
                self.json(422, {"detail": "the request body must be JSON"})
                return True
            result = handle_storyboard_route(storyboards, method, path, body, edits)
            self.json(*(result or (404, {"detail": "not found"})))
            return True

        def do_PATCH(self):
            if not self.authorized():
                return
            if not self.storyboard_route("PATCH"):
                self.json(404, {"detail": "not found"})

        def do_DELETE(self):
            if not self.authorized():
                return
            if not self.storyboard_route("DELETE"):
                self.json(404, {"detail": "not found"})

        # -- routes
        def do_GET(self):
            if not self.authorized():
                return
            path = urlparse(self.path).path
            if path == "/health":
                return self.json(200, health_report(db, storage.root, provider, writer, bool(auth)))
            if self.storyboard_route("GET"):
                return
            if path == "/":
                self.send_response(302)
                self.send_header("Location", "/editor/")
                self.send_header("Content-Length", "0")
                return self.end_headers()
            if path.startswith("/editor/"):
                rel = path[len("/editor/"):] or "index.html"
                target = (STATIC / rel).resolve()
                if STATIC.resolve() not in target.parents:
                    return self.json(404, {"detail": "not found"})
                return self.file(target)
            if path == "/assets":
                return self.json(200, db.list_assets("upload"))
            if m := re.fullmatch(r"/assets/(\w+)/file", path):
                a = db.get_asset(m.group(1))
                return self.file(storage.path_of(a["storage_key"])) if a else self.json(404, {"detail": "asset not found"})
            if path == "/jobs":
                return self.json(200, db.list_jobs())
            if m := re.fullmatch(r"/jobs/(\w+)", path):
                job = db.get_job(m.group(1))
                return self.json(200, {**job, "usage": db.usage_for_job(job["id"])}) if job else self.json(404, {"detail": "job not found"})
            if m := re.fullmatch(r"/jobs/(\w+)/video", path):
                job = db.get_job(m.group(1))
                if not job or job["status"] != "done":
                    return self.json(404, {"detail": "video not ready"})
                return self.file(storage.path_of(db.get_asset(job["asset_id"])["storage_key"]), "video/mp4")
            self.json(404, {"detail": "not found"})

        def do_POST(self):
            if not self.authorized():
                return
            if self.storyboard_route("POST"):
                return
            u = urlparse(self.path)
            if u.path == "/assets":
                name = (parse_qs(u.query).get("name") or [""])[0]
                try:
                    return self.json(201, save_upload(db, storage, name, self.body()))
                except UploadError as exc:
                    return self.json(422, {"detail": str(exc)})
            if u.path in ("/renders", "/timelines/validate"):
                try:
                    doc = json.loads(self.body() or b"{}").get("timeline")
                    tl = parse_timeline(doc)
                except (TimelineError, ValueError, AttributeError) as exc:
                    if u.path == "/timelines/validate":
                        return self.json(200, {"ok": False, "error": str(exc), "duration_s": None})
                    return self.json(422, {"detail": str(exc)})
                if u.path == "/timelines/validate":
                    return self.json(200, {"ok": True, "error": None, "duration_s": tl.estimated_duration()})
                job_id = db.create_job(provider="ffmpeg", model="render-1", mode="render", prompt="",
                                       settings={"timeline": doc})
                return self.json(202, {"id": job_id, "status": "queued"})
            self.json(404, {"detail": "not found"})

    server = ThreadingHTTPServer((host, port), Handler)
    if run_worker:
        threading.Thread(target=worker.run_forever, kwargs={"sleep_s": 0.3}, daemon=True).start()
    return server, worker


def main(argv: list[str] | None = None) -> None:  # pragma: no cover - thin command-line wrapper
    load_env_file()
    ap = argparse.ArgumentParser(description="ClipForge zero-install server (standard library only)")
    ap.add_argument("--host", default=os.environ.get("CLIPFORGE_HOST", "127.0.0.1"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("CLIPFORGE_PORT", "8000")))
    ap.add_argument("--storage", default=os.environ.get("CLIPFORGE_STORAGE", "storage"))
    ap.add_argument("--db", default=os.environ.get("CLIPFORGE_DB", "clipforge.db"))
    a = ap.parse_args(argv)
    srv, _ = make_server(a.port, a.storage, a.db, a.host)
    print(f"ClipForge editor: http://{a.host}:{a.port}/editor/   health: http://{a.host}:{a.port}/health   (Ctrl+C to stop)")
    srv.serve_forever()


if __name__ == "__main__":  # pragma: no cover
    main()
