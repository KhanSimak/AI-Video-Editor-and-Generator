"""Phase 1 gate tests, run against the MockProvider with a fake clock (no real waiting)."""
import subprocess

import pytest

from app.db import Database
from app.providers import MockProvider, ProviderError, VideoRequest
from app.storage import LocalStorage
from app.worker import Worker


class FakeClock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t

    def advance(self, s):
        self.t += s


@pytest.fixture
def env(tmp_path):
    clock = FakeClock()
    db = Database()
    storage = LocalStorage(str(tmp_path / "storage"))
    provider = MockProvider(delay_s=10, clock=clock, sample_dir=str(tmp_path / "samples"))
    worker = Worker(db, provider, storage, clock=clock, backoff_base_s=5)
    return clock, db, storage, provider, worker


def new_job(db, clock, prompt="a red sneaker on a white table", **settings):
    return db.create_job(provider="mock", model="mock-1", mode="text", prompt=prompt,
                         settings={"aspect_ratio": "9:16", "duration_s": 5, **settings},
                         now=clock())


def test_job_goes_queued_running_done_and_video_downloads(env):
    clock, db, storage, _, worker = env
    job_id = new_job(db, clock)
    assert db.get_job(job_id)["status"] == "queued"

    worker.tick()
    assert db.get_job(job_id)["status"] == "running"

    clock.advance(5)  # provider still working (10 s delay)
    worker.tick()
    assert db.get_job(job_id)["status"] == "running"

    clock.advance(10)
    worker.tick()
    job = db.get_job(job_id)
    assert job["status"] == "done"
    asset = db.get_asset(job["asset_id"])
    data = storage.read(asset["storage_key"])
    assert data[4:8] == b"ftyp"  # a real MP4 container
    assert asset["size_bytes"] == len(data)

    usage = db.usage_for_job(job_id)
    assert len(usage) == 1 and usage[0]["seconds"] == 5 and usage[0]["provider"] == "mock"


def test_saved_video_is_playable(env, tmp_path):
    clock, db, storage, _, worker = env
    job_id = new_job(db, clock, aspect_ratio="16:9", duration_s=4)
    for _ in range(3):
        worker.tick()
        clock.advance(11)
    asset = db.get_asset(db.get_job(job_id)["asset_id"])
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=width,height:format=duration",
         "-of", "default=nw=1", str(storage.root / asset["storage_key"])],
        capture_output=True, text=True, check=True).stdout
    assert "width=640" in out and "height=360" in out and "duration=4" in out


def test_failing_job_retries_three_times_then_errors(env):
    clock, db, _, _, worker = env
    job_id = new_job(db, clock, prompt="[fail] this always fails")

    seen_attempts = []
    for _ in range(40):  # plenty of ticks; time moves 6 s each
        worker.tick()
        job = db.get_job(job_id)
        if not seen_attempts or seen_attempts[-1] != job["attempts"]:
            seen_attempts.append(job["attempts"])
        if job["status"] == "failed":
            break
        clock.advance(6)

    job = db.get_job(job_id)
    assert job["status"] == "failed"
    assert job["attempts"] == 3
    assert "simulated generation failure" in job["error"]
    assert seen_attempts == [0, 1, 2, 3]
    assert db.usage_for_job(job_id) == []  # failed jobs cost nothing


def test_retry_waits_grow_between_attempts(env):
    clock, db, _, _, worker = env
    job_id = new_job(db, clock, prompt="[boom] provider outage")
    start = clock()

    worker.tick()  # attempt 1 fails at once -> retry in 5 s
    job = db.get_job(job_id)
    assert (job["status"], job["attempts"], job["next_run_at"] - start) == ("queued", 1, 5)

    worker.tick()  # not due yet -> nothing happens
    assert db.get_job(job_id)["attempts"] == 1

    clock.advance(5)
    worker.tick()  # attempt 2 fails -> retry in 10 s
    job = db.get_job(job_id)
    assert job["attempts"] == 2 and job["next_run_at"] - clock() == 10

    clock.advance(10)
    worker.tick()  # attempt 3 fails -> give up
    assert db.get_job(job_id)["status"] == "failed"


def test_provider_exception_does_not_stop_other_jobs(env):
    clock, db, _, provider, worker = env
    bad = new_job(db, clock, prompt="[boom]")
    good = new_job(db, clock)
    worker.tick()
    assert db.get_job(bad)["attempts"] == 1
    assert db.get_job(good)["status"] == "running"


@pytest.mark.parametrize("kwargs", [{"duration_s": 30}, {"duration_s": 1}, {"aspect_ratio": "1:1"}])
def test_invalid_settings_are_rejected(env, kwargs):
    _, _, _, provider, _ = env
    with pytest.raises(ProviderError):
        provider.create(VideoRequest(prompt="x", **kwargs))


def test_storage_blocks_path_escape(env):
    _, _, storage, _, _ = env
    with pytest.raises(ValueError):
        storage.save("../evil.mp4", b"x")
