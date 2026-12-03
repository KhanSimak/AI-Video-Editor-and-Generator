"""One command to start ClipForge:   python -m app.serve

Uses the FastAPI app (uvicorn) when those packages are installed, and otherwise falls back to the
standard-library server, which serves the same routes. Force a choice with CLIPFORGE_SERVER=fastapi|devserver.
Reads backend/.env first. Host/port: CLIPFORGE_HOST (default 127.0.0.1; use 0.0.0.0 in Docker), CLIPFORGE_PORT (8000).
"""
from __future__ import annotations

import importlib.util
import os
import sys

from .config import load_env_file


def choose_server(preference: str, have_fastapi: bool, have_uvicorn: bool) -> tuple[str, str]:
    """-> (which server, message). Pure function so it can be tested."""
    preference = (preference or "auto").lower()
    if preference not in ("auto", "fastapi", "devserver"):
        raise SystemExit(f"CLIPFORGE_SERVER must be auto, fastapi or devserver (got {preference!r})")
    if preference == "devserver":
        return "devserver", "using the standard-library server (CLIPFORGE_SERVER=devserver)"
    if have_fastapi and have_uvicorn:
        return "fastapi", "using FastAPI + uvicorn"
    missing = " and ".join(n for n, ok in (("fastapi", have_fastapi), ("uvicorn", have_uvicorn)) if not ok)
    if preference == "fastapi":
        raise SystemExit(f"CLIPFORGE_SERVER=fastapi but {missing} is not installed: pip install -r requirements.txt")
    return "devserver", f"{missing} not installed, so using the standard-library server (same routes). pip install -r requirements.txt to use FastAPI"


def main() -> None:  # pragma: no cover - thin wrapper
    loaded = load_env_file()
    which, why = choose_server(os.environ.get("CLIPFORGE_SERVER", "auto"), importlib.util.find_spec("fastapi") is not None,
                               importlib.util.find_spec("uvicorn") is not None)
    host, port = os.environ.get("CLIPFORGE_HOST", "127.0.0.1"), int(os.environ.get("CLIPFORGE_PORT", "8000"))
    print(f"ClipForge: {why}" + (f"; loaded {len(loaded)} setting(s) from .env" if loaded else ""), flush=True)
    print(f"  editor: http://{host}:{port}/editor/    health: http://{host}:{port}/health", flush=True)
    if which == "fastapi":
        import uvicorn
        uvicorn.run("app.api:app", host=host, port=port)
    else:
        from .devserver import make_server
        srv, _ = make_server(port, os.environ.get("CLIPFORGE_STORAGE", "storage"),
                             os.environ.get("CLIPFORGE_DB", "clipforge.db"), host)
        try:
            srv.serve_forever()
        except KeyboardInterrupt:
            sys.exit(0)


if __name__ == "__main__":  # pragma: no cover
    main()
