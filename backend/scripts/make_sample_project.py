"""Create a demo project with NO AI and NO API key: generated pictures, a video clip, a logo and
music, plus a ~60 second timeline.json that uses every Phase 3 feature.

    python scripts/make_sample_project.py --storage demo_storage
    python scripts/render_timeline.py demo_storage/timeline.json demo.mp4 --storage demo_storage
"""
import argparse
import json
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw

PALETTE = [(231, 76, 60), (52, 152, 219), (46, 204, 113), (155, 89, 182), (241, 196, 15), (26, 188, 156)]


def picture(path: Path, size, color, label):
    img = Image.new("RGB", size, color)
    d = ImageDraw.Draw(img)
    w, h = size
    for i in range(0, w, 80):                       # simple pattern so motion is visible
        d.line([(i, 0), (i, h)], fill=tuple(min(255, c + 40) for c in color), width=4)
    d.ellipse([w * .3, h * .3, w * .7, h * .7], outline="white", width=12)
    d.text((w * .45, h * .48), label, fill="white")
    img.save(path)


def ff(*args):
    subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", *args], check=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--storage", default="demo_storage")
    root = Path(ap.parse_args().storage)
    up = root / "uploads"
    up.mkdir(parents=True, exist_ok=True)

    for i, color in enumerate(PALETTE):
        size = (1600, 900) if i % 2 == 0 else (900, 1600)      # mix landscape and portrait
        picture(up / f"photo{i}.png", size, color, f"photo {i}")
    Image.new("RGBA", (300, 120), (255, 255, 255, 230)).save(up / "logo.png")
    ff("-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=30:duration=8", "-f", "lavfi",
       "-i", "sine=frequency=220:duration=8", "-c:v", "libx264", "-pix_fmt", "yuv420p",
       "-c:a", "aac", str(up / "clip.mp4"))
    ff("-f", "lavfi", "-i", "sine=frequency=330:duration=20", str(up / "music.wav"))

    motions = ["zoom_in", "pan_left", "zoom_out", "pan_right"]
    transitions = ["fade", "dissolve", "slideleft", "wipeleft", "circleopen", "slideright"]
    clips = []
    for i in range(12):                                         # 12 x 6 s - 11 x 0.5 s overlap
        clip = {"type": "image", "src": f"uploads/photo{i % 6}.png", "duration_s": 6,
                "motion": motions[i % 4], "fit": ["cover", "blur", "contain"][i % 3]}
        if i == 5:
            clip = {"type": "video", "src": "uploads/clip.mp4", "duration_s": 6, "trim_start_s": 1,
                    "fit": "blur"}
        if i:
            clip["transition_in"] = {"type": transitions[i % 6], "duration_s": 0.5}
        clips.append(clip)
    timeline = {
        "aspect_ratio": "9:16", "resolution": 720, "fps": 30, "clips": clips,
        "texts": [{"text": "SUMMER SALE", "start_s": 1, "end_s": 5, "position": "top", "size_pct": 8},
                  {"text": "Shop now", "start_s": 52, "end_s": 59, "position": "center", "size_pct": 9}],
        "captions": [{"text": "Every clip here is made by FFmpeg - no AI, no API key.",
                      "start_s": 6, "end_s": 12}],
        "music": {"src": "uploads/music.wav", "volume": 0.3, "fade_out_s": 2},
        "logo": {"src": "uploads/logo.png", "position": "top_right", "width_pct": 22},
    }
    (root / "timeline.json").write_text(json.dumps(timeline, indent=2))
    print(f"Created {root}/timeline.json  (expected length ~{12 * 6 - 11 * 0.5:.1f}s)")


if __name__ == "__main__":
    main()
