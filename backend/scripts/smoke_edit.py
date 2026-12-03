"""ONE real LLM call for an edit command (Gemini). Costs a fraction of a cent.

    export GEMINI_API_KEY=...
    python scripts/smoke_edit.py "make the intro shorter and add a title \"Summer Sale\""
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.db import Database  # noqa: E402
from app.edits import EditService  # noqa: E402
from app.llm import get_writer  # noqa: E402
from app.storyboards import ServiceError  # noqa: E402

SAMPLE = {"version": 1, "aspect_ratio": "9:16", "resolution": 720, "fps": 30,
          "clips": [{"type": "image", "src": "uploads/a.png", "duration_s": 4, "motion": "zoom_in", "fit": "cover"},
                    {"type": "image", "src": "uploads/b.png", "duration_s": 5, "motion": "none", "fit": "cover",
                     "transition_in": {"type": "fade", "duration_s": 0.5}}],
          "texts": [], "captions": []}

command = sys.argv[1] if len(sys.argv) > 1 else "make the intro shorter and add a title \"Summer Sale\" at the start"
try:
    out = EditService(Database(), get_writer("gemini")).propose({"command": command, "timeline": SAMPLE})
except ServiceError as exc:
    sys.exit(f"FAILED: {exc}")
print(f"reply: {out['reply']}\noperations: {json.dumps(out['operations'])}\nchanges:")
for c in out["changes"]:
    print("  -", c)
