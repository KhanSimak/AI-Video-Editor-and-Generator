"""One routing table for the storyboard/preset endpoints, used by BOTH the FastAPI app (api.py)
and the zero-install server (devserver.py). Framework-free, so it is unit-tested directly."""
from __future__ import annotations

import re

from .storyboards import ServiceError, StoryboardService

_SB = r"/storyboards/(\w+)"
_SC = _SB + r"/scenes/(\w+)"


def handle(svc: StoryboardService, method: str, path: str, body: dict | None, edits=None):
    """Return (status, json) for a storyboard/preset request, or None if the path is not ours."""
    body = body if isinstance(body, dict) else {}
    table = [
        ("GET", r"/presets", lambda: (200, svc.presets())),
        ("POST", r"/storyboards", lambda: (201, svc.create(body))),
        ("GET", r"/storyboards", lambda: (200, svc.list())),
        ("GET", _SB, lambda i: (200, svc.get(i))),
        ("PATCH", _SB, lambda i: (200, svc.patch(i, body))),
        ("POST", _SB + r"/scenes", lambda i: (201, svc.add_scene(i, body))),
        ("PATCH", _SC, lambda i, s: (200, svc.patch_scene(i, s, body))),
        ("DELETE", _SC, lambda i, s: (200, svc.delete_scene(i, s))),
        ("POST", _SC + r"/move", lambda i, s: (200, svc.move_scene(i, s, body))),
        ("POST", _SC + r"/regenerate", lambda i, s: (200, svc.regenerate_scene(i, s, body))),
        ("POST", _SB + r"/clips", lambda i: (202, svc.generate_clips(i))),
        ("POST", _SB + r"/timeline", lambda i: (200, svc.build_timeline(i))),
    ]
    if edits is not None:
        table.append(("POST", r"/edits", lambda: (200, edits.propose(body))))
    for verb, pattern, fn in table:
        m = re.fullmatch(pattern, path.rstrip("/") or "/")
        if m and verb == method:
            try:
                return fn(*m.groups())
            except ServiceError as exc:
                return exc.status, {"detail": str(exc)}
    return None
