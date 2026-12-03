"""The worker: moves jobs queued -> running -> done / failed, with retries.

A failed attempt (provider says failed, or any exception from the adapter) is
retried with growing waits (base * 2^(attempt-1) seconds) until max_attempts is
reached; then the job is marked failed with the last error.
"""
from __future__ import annotations

import logging
import time
from typing import Callable

from .db import Database
from .media import probe_duration
from .providers import ProviderError, VideoProvider, VideoRequest
from .providers.base import DONE, FAILED
from .render import RenderError, render_timeline
from .storage import LocalStorage
from .timeline import TimelineError, parse_timeline

log = logging.getLogger("clipforge.worker")

POLL_INTERVAL_S = 2.0


class Worker:
    def __init__(self, db: Database, provider: VideoProvider, storage: LocalStorage,
                 clock: Callable[[], float] = time.time, backoff_base_s: float = 5.0):
        self.db, self.provider, self.storage = db, provider, storage
        self.clock, self.backoff_base_s = clock, backoff_base_s

    def tick(self) -> int:
        """Process every job that is due right now. Returns how many were touched."""
        jobs = self.db.due_jobs(self.clock())
        for job in jobs:
            try:
                self._advance(job)
            except Exception as exc:  # one bad job must never stop the worker
                log.exception("job %s crashed", job["id"])
                self._attempt_failed(job, f"{type(exc).__name__}: {exc}",
                                     getattr(exc, "retryable", True))
        return len(jobs)

    def run_forever(self, sleep_s: float = 1.0) -> None:  # pragma: no cover - loop
        while True:
            self.tick()
            time.sleep(sleep_s)

    # -- state machine -------------------------------------------------
    def _advance(self, job: dict) -> None:
        now = self.clock()
        if job["mode"] == "render":
            return self._render(job)
        if job["status"] == "queued":
            req = VideoRequest(prompt=job["prompt"], mode=job["mode"], **job["settings"])
            try:
                provider_job_id = self.provider.create(req)
            except ProviderError as exc:
                return self._attempt_failed(job, str(exc), exc.retryable)
            self.db.update_job(job["id"], now, status="running",
                               provider_job_id=provider_job_id,
                               next_run_at=now + POLL_INTERVAL_S, error=None)
            return

        status = self.provider.status(job["provider_job_id"])
        if status.state == DONE:
            self._complete(job)
        elif status.state == FAILED:
            self._attempt_failed(job, status.error or "provider reported failure",
                                 status.retryable)
        else:
            self.db.update_job(job["id"], now, next_run_at=now + POLL_INTERVAL_S)

    def _render(self, job: dict) -> None:
        """Standard mode: render a timeline with FFmpeg. Free, so no provider is involved.

        Runs inside tick(), so a long render delays other jobs (fine for one worker;
        move to its own process when you need parallel renders). A job found 'running'
        here means the worker died mid-render, so it is simply rendered again.
        """
        now = self.clock()
        self.db.update_job(job["id"], now, status="running", error=None)
        try:
            timeline = parse_timeline(job["settings"]["timeline"])
        except TimelineError as exc:
            return self._attempt_failed(job, f"invalid timeline: {exc}", retryable=False)
        key = f"renders/{job['id']}.mp4"
        try:
            result = render_timeline(timeline, self.storage.path_of,
                                     self.storage.path_of(key, create_parent=True))
        except RenderError as exc:
            return self._attempt_failed(job, str(exc), exc.retryable)
        now = self.clock()
        size = self.storage.path_of(key).stat().st_size
        asset_id = self.db.add_asset(kind="final", storage_key=key, duration_s=result.duration_s,
                                     size_bytes=size, now=now)
        self.db.add_usage(job_id=job["id"], provider="ffmpeg", model="render-1",
                          seconds=result.duration_s, est_cost_usd=0.0, now=now)
        self.db.update_job(job["id"], now, status="done", asset_id=asset_id, error=None)

    def _complete(self, job: dict) -> None:
        now = self.clock()
        data = self.provider.fetch(job["provider_job_id"])
        key = f"clips/{job['id']}.mp4"
        self.storage.save(key, data)  # copy to OUR storage right away (Kling deletes after 30 days)
        settings = job["settings"]
        # The provider may choose the clip length itself, so measure the real file.
        seconds = probe_duration(data) or settings.get("duration_s") or 0
        asset_id = self.db.add_asset(kind="clip", storage_key=key, duration_s=seconds,
                                     size_bytes=len(data), now=now)
        req = VideoRequest(prompt=job["prompt"], mode=job["mode"], **settings)
        self.db.add_usage(job_id=job["id"], provider=job["provider"], model=job["model"],
                          seconds=seconds,
                          est_cost_usd=self.provider.estimate_cost(req, seconds), now=now)
        self.db.update_job(job["id"], now, status="done", asset_id=asset_id, error=None)

    def _attempt_failed(self, job: dict, error: str, retryable: bool = True) -> None:
        now = self.clock()
        attempts = job["attempts"] + 1
        if not retryable or attempts >= job["max_attempts"]:
            self.db.update_job(job["id"], now, status="failed", attempts=attempts, error=error)
        else:
            wait = self.backoff_base_s * 2 ** (attempts - 1)
            self.db.update_job(job["id"], now, status="queued", attempts=attempts,
                               provider_job_id=None, next_run_at=now + wait, error=error)
