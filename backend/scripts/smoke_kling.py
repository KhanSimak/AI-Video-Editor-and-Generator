"""One real Kling call. COSTS MONEY (one 5 s clip, about $0.21 at 720p without audio per Kling's pricing page).
Run once to confirm the adapter works against the live API before using it for anything else.

    # put KLING_API_KEY=... in backend/.env (or export it), then:
    cd backend && python scripts/smoke_kling.py "a red sneaker rotating on a white table"
    python scripts/smoke_kling.py "slow push in" path/to/product.jpg        # image-to-video (JPG or PNG)

Prints the request settings, the real clip length, the estimated cost and the file path.
If this fails, paste the error back: the request/response handling was written from Kling's docs
and has not been run against the live service.
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import load_env_file  # noqa: E402
from app.media import probe_duration  # noqa: E402
from app.providers import KlingProvider, VideoRequest  # noqa: E402


def main() -> None:
    load_env_file()
    prompt = sys.argv[1] if len(sys.argv) > 1 else "a red sneaker rotating on a white table"
    image = sys.argv[2] if len(sys.argv) > 2 else None
    p = KlingProvider.from_env()
    req = VideoRequest(prompt=prompt, mode="image" if image else "text", image_path=image, aspect_ratio="9:16", duration_s=5)
    print(f"model={p.model} mode={req.mode} resolution={p.resolution} base={p.base_url}")
    start = time.time()
    job = p.create(req)
    print(f"task id: {job} (polling every 5 s; clips usually take a minute or more)")
    while (s := p.status(job)).state == "running":
        time.sleep(5)
        if time.time() - start > 900:
            sys.exit("gave up after 15 minutes; the task may still finish in the Kling console")
    if s.state != "done":
        sys.exit(f"FAILED (retryable={s.retryable}): {s.error}")
    data = p.fetch(job)
    out = Path("smoke_kling.mp4")
    out.write_bytes(data)
    secs = probe_duration(data)
    print(f"ok in {time.time() - start:.0f}s -> {out} ({len(data) / 1e6:.1f} MB, {secs}s)")
    print(f"estimated cost: ${p.estimate_cost(req, secs):.2f} (rate from Kling's pricing page, override with CLIPFORGE_KLING_USD_PER_SEC)")


if __name__ == "__main__":
    main()
