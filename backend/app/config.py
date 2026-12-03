"""Runtime configuration: a tiny .env loader and the optional password for a hosted demo.

No third-party package is needed. Real environment variables always win over the .env file.
"""
from __future__ import annotations

import base64
import hmac
import os
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent


def parse_env(text: str) -> dict[str, str]:
    """KEY=value lines; blank lines and # comments are ignored; matching quotes around a value are removed."""
    out: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip().removeprefix("export ").strip(), value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        elif " #" in value:                                  # trailing comment on an unquoted value
            value = value.split(" #", 1)[0].rstrip()
        if key:
            out[key] = value
    return out


def load_env_file(path: str | os.PathLike | None = None) -> list[str]:
    """Load backend/.env (or CLIPFORGE_ENV_FILE / `path`) into os.environ. Returns the names it set."""
    candidates = [Path(path)] if path else [Path(os.environ["CLIPFORGE_ENV_FILE"])] if os.environ.get("CLIPFORGE_ENV_FILE") \
        else [Path.cwd() / ".env", BACKEND_DIR / ".env"]
    for candidate in candidates:
        if candidate.is_file():
            loaded = []
            for key, value in parse_env(candidate.read_text(encoding="utf-8-sig")).items():
                if key not in os.environ:
                    os.environ[key] = value
                    loaded.append(key)
            return loaded
    return []


def basic_auth_ok(header: str | None, configured: str | None) -> bool:
    """True if no password is configured, or the 'Authorization: Basic ...' header matches user:password."""
    if not configured:
        return True
    if not header or not header.lower().startswith("basic "):
        return False
    try:
        given = base64.b64decode(header[6:].strip()).decode("utf-8")
    except (ValueError, UnicodeDecodeError):
        return False
    return hmac.compare_digest(given.encode(), configured.encode())


def daily_budget_usd() -> float | None:
    raw = os.environ.get("CLIPFORGE_DAILY_AI_BUDGET_USD", "").strip()
    if not raw:
        return None
    try:
        return float(raw)
    except ValueError:
        raise ValueError(f"CLIPFORGE_DAILY_AI_BUDGET_USD must be a number of dollars, got {raw!r}") from None


def cors_origin(origin: str | None, configured: str | None) -> str | None:
    """CLIPFORGE_CORS_ORIGINS = comma-separated list of exact origins (e.g. https://my-app.vercel.app) or *.
    Returns the value for Access-Control-Allow-Origin, or None when the request origin is not allowed."""
    if not origin or not configured:
        return None
    allowed = [o.strip().rstrip("/") for o in configured.split(",") if o.strip()]
    if "*" in allowed:
        return "*"
    return origin if origin.rstrip("/") in allowed else None
