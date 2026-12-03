"""One real Gemini Omni Flash call. COSTS MONEY (about one clip). Run once to confirm
the adapter works against the live API before using it for anything else.

    export GEMINI_API_KEY=...
    cd backend && python3 scripts/smoke_gemini.py "a red sneaker rotating on a white table"
    python3 scripts/smoke_gemini.py "slow zoom" path/to/product.jpg      # image-to-video

Prints the request settings, the real clip length, the estimated cost, and the file path.
If this fails, paste the error back: the adapter's response parsing is the part not yet
verified against the live API.
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.media import probe_duration  # noqa: E402
from app.providers import GeminiOmniProvider, VideoRequest  # noqa: E402


def main() -> None:
    prompt = sys.argv[1] if len(sys.argv) > 1 else "a red sneaker rotating on a white table"
    image = sys.argv[2] if len(sys.argv) > 2 else None
    p = GeminiOmniProvider.from_env()
    req = VideoRequest(prompt=prompt, mode="image" if image else "text", image_path=image,
                       aspect_ratio="9:16")
    print(f"model={p.model} mode={req.mode} aspect={req.aspect_ratio} resolution={p.resolution}")
    start = time.time()
    job = p.create(req)
    while (s := p.status(job)).state == "running":
        time.sleep(2)
    if s.state != "done":
        sys.exit(f"FAILED (retryable={s.retryable}): {s.error}")
    data = p.fetch(job)
    out = Path("smoke_clip.mp4")
    out.write_bytes(data)
    secs = probe_duration(data)
    print(f"ok in {time.time() - start:.0f}s -> {out} ({len(data) / 1e6:.1f} MB, {secs}s)")
    print(f"estimated cost: ${p.estimate_cost(req, secs):.2f} (rate is an UNVERIFIED estimate)")


if __name__ == "__main__":
    main()
