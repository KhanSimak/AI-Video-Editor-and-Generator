"""Fill the editor's library with demo media (generated pictures, a video clip, a logo, music) so you can
test every feature without your own files. Safe to run twice: files that already exist are skipped.

    python scripts/seed_demo.py                       # uses CLIPFORGE_DB / CLIPFORGE_STORAGE or ./clipforge.db and ./storage
    python scripts/seed_demo.py --db clipforge.db --storage storage

Stop the server first if you see 'database is locked' (SQLite allows one writer at a time).
"""
import argparse
import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PIL import Image, ImageDraw, ImageFont  # noqa: E402

from app.assets import save_upload  # noqa: E402
from app.config import load_env_file  # noqa: E402
from app.db import Database  # noqa: E402
from app.storage import LocalStorage  # noqa: E402

ROOMS = [("exterior.png", "Exterior", (255, 183, 94), (60, 120, 200)), ("living-room.png", "Living room", (235, 214, 180), (120, 90, 70)),
         ("kitchen.png", "Kitchen", (240, 240, 235), (70, 110, 100)), ("bedroom.png", "Bedroom", (200, 190, 230), (80, 70, 120)),
         ("garden.png", "Garden", (150, 210, 140), (30, 90, 50)), ("pool.png", "Pool", (120, 210, 235), (20, 90, 150))]


def font(size):
    try:
        return ImageFont.load_default(size=size)
    except TypeError:                                    # very old Pillow
        return ImageFont.load_default()


def make_photo(label, top, bottom, size=(1600, 900)):
    img = Image.new("RGB", size)
    px = img.load()
    for y in range(size[1]):                              # vertical gradient
        t = y / (size[1] - 1)
        row = tuple(int(top[i] * (1 - t) + bottom[i] * t) for i in range(3))
        for x in range(size[0]):
            px[x, y] = row
    d = ImageDraw.Draw(img)
    d.rectangle([size[0] * .18, size[1] * .42, size[0] * .82, size[1] * .88], outline=(255, 255, 255), width=10)   # a "frame" so zoom/pan is visible
    d.ellipse([size[0] * .62, size[1] * .08, size[0] * .74, size[1] * .08 + size[0] * .12], fill=(255, 245, 200))
    d.text((size[0] * .22, size[1] * .55), label, fill=(255, 255, 255), font=font(150))
    return img


def ffmpeg(*args):
    subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y", *args], check=True)


def main():
    load_env_file()
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=os.environ.get("CLIPFORGE_DB", "clipforge.db"))
    ap.add_argument("--storage", default=os.environ.get("CLIPFORGE_STORAGE", "storage"))
    args = ap.parse_args()
    db, storage = Database(args.db), LocalStorage(args.storage)
    have = {(a.get("meta") or {}).get("name") for a in db.list_assets("upload", limit=1000)}
    added = []
    with tempfile.TemporaryDirectory(prefix="clipforge-seed-") as tmp:
        tmp = Path(tmp)

        def add(name, make):
            if name in have:
                return
            path = tmp / name
            make(path)
            save_upload(db, storage, name, path.read_bytes())
            added.append(name)

        for name, label, top, bottom in ROOMS:
            add(name, lambda p, l=label, t=top, b=bottom: make_photo(l, t, b).save(p))
        add("logo.png", lambda p: Image.new("RGBA", (400, 160), (255, 255, 255, 235)).save(p))
        add("walkthrough.mp4", lambda p: ffmpeg("-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=30:duration=6", "-f", "lavfi",
                                                "-i", "sine=frequency=220:duration=6", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(p)))
        add("soft-music.wav", lambda p: ffmpeg("-f", "lavfi", "-i", "sine=frequency=261:duration=40", "-f", "lavfi", "-i", "sine=frequency=329:duration=40",
                                               "-filter_complex", "amix=inputs=2,afade=t=in:d=2,afade=t=out:st=36:d=4", str(p)))
    print(f"Added {len(added)} file(s): {', '.join(added) if added else 'nothing new'}")
    print(f"Library now has {len(db.list_assets('upload', limit=1000))} uploads (db: {args.db}, storage: {args.storage}).")


if __name__ == "__main__":
    main()
