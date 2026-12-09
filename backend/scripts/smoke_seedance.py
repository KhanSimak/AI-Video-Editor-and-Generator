"""One real Seedance (BytePlus) call. Uses your FREE quota (one 5 s 720p clip).
Run once to confirm the adapter works against the live API before relying on it.

    # put ARK_API_KEY=... in backend/.env (or export it), then:
    cd backend && python scripts/smoke_seedance.py "a red sneaker rotating on a white table"
    python scripts/smoke_seedance.py "slow push in" path/to/product.jpg        # image-to-video

Prints the model, the real clip length, the estimated cost and the file path.
If this fails, paste the error back: the request/response handling was written from the
provider's docs and has not been run against the live service.
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import load_env_file  # noqa: E402
from app.media import probe_duration  # noqa: E402
from app.providers import SeedanceProvider, VideoRequest  # noqa: E402


def main() -> None:
    load_env_file()
    prompt = sys.argv[1] if len(sys.argv) > 1 else "a red sneaker rotating on a white table"
    image = sys.argv[2] if len(sys.argv) > 2 else None
    p = SeedanceProvider.from_env()
    req = VideoRequest(prompt=prompt, mode="image" if image else "text", image_path=image, aspect_ratio="9:16", duration_s=5)
    print(f"model={p.model} mode={req.mode} base={p.base_url}")
    start = time.time()
    job = p.create(req)
    print(f"task id: {job} (polling every 5 s; clips usually take a minute or more)")
    while (s := p.status(job)).state == "running":
        time.sleep(5)
        if time.time() - start > 900:
            sys.exit("gave up after 15 minutes; the task may still finish in the provider console")
    if s.state != "done":
        sys.exit(f"FAILED (retryable={s.retryable}): {s.error}")
    data = p.fetch(job)
    out = Path("smoke_seedance.mp4")
    out.write_bytes(data)
    secs = probe_duration(data)
    print(f"ok in {time.time() - start:.0f}s -> {out} ({len(data) / 1e6:.1f} MB, {secs}s)")
    print(f"estimated cost: ${p.estimate_cost(req, secs):.2f} (0.00 while inside the free quota; check your provider console for the real balance)")


if __name__ == "__main__":
    main()
