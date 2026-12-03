import pytest

from app.media import missing_tools


def pytest_sessionstart(session):
    missing = missing_tools()
    if missing:
        pytest.exit(f"Required FFmpeg program(s) not found on PATH: {', '.join(missing)}. "
                    "ffmpeg and ffprobe are separate programs; install the full FFmpeg package "
                    "(e.g. `sudo apt install ffmpeg`, `brew install ffmpeg`) and reopen the terminal.", 2)
