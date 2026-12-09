"""One real free clip through a Hugging Face Space (no card). Uses a few of your free daily GPU minutes.

    # put HF_TOKEN=hf_... in backend/.env (free token from huggingface.co/settings/tokens), then:
    cd backend && python scripts/smoke_hfspace.py --info                        # what does this Space expect?
    python scripts/smoke_hfspace.py "a red sneaker rotating on a white table"   # text-to-video
    python scripts/smoke_hfspace.py "slow push in" path/to/photo.jpg            # image-to-video

Prints the Space, the real clip length and where the file went. If it fails, run --info first: Spaces change,
and the fix is usually CLIPFORGE_HF_API_NAME or CLIPFORGE_HF_EXTRA in .env. A quota message means today's free
GPU minutes are used up (they reset about 24 hours after you first used them).
"""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import load_env_file  # noqa: E402
from app.media import probe_duration  # noqa: E402
from app.providers import HFSpaceProvider, ProviderError, VideoRequest  # noqa: E402


def main() -> None:
    load_env_file()
    args = [a for a in sys.argv[1:] if a != "--info"]
    p = HFSpaceProvider.from_env()
    if "--info" in sys.argv:
        info = p.describe()
        for name, ep in (info.get("named_endpoints") or {}).items():
            print(name)
            for prm in ep.get("parameters", []):
                dflt = "default " + json.dumps(prm.get("parameter_default")) if prm.get("parameter_has_default") else "no default"
                print(f"    {prm['parameter_name']:<22} {prm.get('component', '?'):<10} {dflt}")
        return
    prompt = args[0] if args else "a red sneaker rotating on a white table"
    image = args[1] if len(args) > 1 else None
    req = VideoRequest(prompt=prompt, mode="image" if image else "text", image_path=image, aspect_ratio="16:9")
    print(f"space={p.space} mode={req.mode}")
    start = time.time()
    try:
        job = p.create(req)
        print("submitted; waiting in the Space's queue (a minute or two is normal)")
        while (s := p.status(job)).state == "running":
            time.sleep(3)
            if time.time() - start > 900:
                sys.exit("gave up after 15 minutes")
        if s.state != "done":
            sys.exit(f"FAILED (retryable={s.retryable}): {s.error}")
        data = p.fetch(job)
    except ProviderError as exc:
        sys.exit(f"FAILED (retryable={exc.retryable}): {exc}")
    out = Path("smoke_hfspace.mp4")
    out.write_bytes(data)
    print(f"ok in {time.time() - start:.0f}s -> {out} ({len(data) / 1e6:.1f} MB, {probe_duration(data)}s). Cost: $0.00")


if __name__ == "__main__":
    main()
