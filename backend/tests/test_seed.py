import subprocess
import sys
from pathlib import Path

from app.db import Database

SCRIPT = Path(__file__).parent.parent / "scripts" / "seed_demo.py"


def seed(tmp_path):
    return subprocess.run([sys.executable, str(SCRIPT), "--db", str(tmp_path / "d.db"), "--storage", str(tmp_path / "st")],
                          capture_output=True, text=True, timeout=120, cwd=tmp_path)


def test_seed_fills_the_library_and_is_safe_to_repeat(tmp_path):
    first = seed(tmp_path)
    assert first.returncode == 0, first.stderr
    assert "Added 9 file(s)" in first.stdout
    db = Database(str(tmp_path / "d.db"))
    media = {a["meta"]["name"]: a["meta"]["media"] for a in db.list_assets("upload")}
    assert media["living-room.png"] == "image" and media["walkthrough.mp4"] == "video" and media["soft-music.wav"] == "audio"
    assert sum(1 for m in media.values() if m == "image") == 7                      # six rooms + the logo
    second = seed(tmp_path)
    assert "Added 0 file(s)" in second.stdout and len(Database(str(tmp_path / "d.db")).list_assets("upload")) == 9
