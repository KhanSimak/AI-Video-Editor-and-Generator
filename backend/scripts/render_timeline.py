"""Render a timeline.json to an MP4 with FFmpeg (Standard mode - free, no API key).

    python scripts/render_timeline.py demo_storage/timeline.json demo.mp4 --storage demo_storage
"""
import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.render import RenderError, render_timeline  # noqa: E402
from app.storage import LocalStorage  # noqa: E402
from app.timeline import TimelineError, parse_timeline  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("timeline")
    ap.add_argument("output")
    ap.add_argument("--storage", default="storage", help="folder that the timeline's src keys are relative to")
    args = ap.parse_args()
    try:
        tl = parse_timeline(json.loads(Path(args.timeline).read_text()))
        started = time.time()
        res = render_timeline(tl, LocalStorage(args.storage).path_of, args.output)
    except (TimelineError, RenderError) as exc:
        sys.exit(f"ERROR: {exc}")
    print(f"OK {args.output}: {res.duration_s:.1f}s, {res.width}x{res.height}, "
          f"{res.segments} clips, rendered in {time.time() - started:.1f}s, cost $0")


if __name__ == "__main__":
    main()
