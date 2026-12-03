"""Phase 8 runtime layer: .env loading, password gate, spend cap, health report, server choice."""
import base64
import json
import threading
import urllib.error
import urllib.request

import pytest

from app.budget import BudgetExceeded, check_budget, start_of_day
from app.config import basic_auth_ok, daily_budget_usd, load_env_file, parse_env
from app.db import Database
from app.devserver import make_server
from app.health import analyse_ffmpeg, report
from app.serve import choose_server


# -- .env ---------------------------------------------------------------------------------------------------
def test_parse_env_handles_real_world_files():
    text = ('# comment\n\nA=1\nB = two \nexport C=3\nD="quoted value"\nE=\'single\'\nF=has=equals\n'
            'G=value # trailing comment\nH=\nnot a setting\n=novalue\nI="keep # inside"\n')
    assert parse_env(text) == {"A": "1", "B": "two", "C": "3", "D": "quoted value", "E": "single", "F": "has=equals",
                               "G": "value", "H": "", "I": "keep # inside"}


def test_load_env_file_never_overrides_real_environment_variables(tmp_path, monkeypatch):
    f = tmp_path / ".env"
    f.write_bytes("﻿CF_A=from-file\nCF_B=from-file\n".encode("utf-8"))             # Windows editors add a BOM
    monkeypatch.setenv("CF_B", "from-shell")
    monkeypatch.delenv("CF_A", raising=False)
    assert load_env_file(f) == ["CF_A"]
    import os
    assert os.environ["CF_A"] == "from-file" and os.environ["CF_B"] == "from-shell"
    monkeypatch.delenv("CF_A")


def test_env_file_location_and_missing_file(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("CLIPFORGE_ENV_FILE", raising=False)
    assert load_env_file(tmp_path / "nope.env") == []
    custom = tmp_path / "custom.env"
    custom.write_text("CF_C=1\n")
    monkeypatch.setenv("CLIPFORGE_ENV_FILE", str(custom))
    monkeypatch.delenv("CF_C", raising=False)
    assert load_env_file() == ["CF_C"]
    monkeypatch.delenv("CF_C")


# -- password gate ------------------------------------------------------------------------------------------------
def b(user_pass):
    return "Basic " + base64.b64encode(user_pass.encode()).decode()


def test_basic_auth_rules():
    assert basic_auth_ok(None, None) and basic_auth_ok("anything", "")           # no password configured: open
    assert basic_auth_ok(b("demo:s3cret"), "demo:s3cret")
    assert basic_auth_ok(b("demo:pa:ss"), "demo:pa:ss")                           # colons in the password are fine
    for header in (None, "", "Basic", "Basic !!!notbase64", b("demo:wrong"), b("other:s3cret"), "Bearer abc", b("demo:s3cret ")):
        assert not basic_auth_ok(header, "demo:s3cret"), header


# -- spend cap --------------------------------------------------------------------------------------------------------
def spend(db, usd, when):
    job = db.create_job(provider="gemini", model="m", mode="text", prompt="p", settings={}, now=when)
    db.add_usage(job_id=job, provider="gemini", model="m", seconds=5, est_cost_usd=usd, now=when)


def test_budget_off_by_default_and_checked_when_set(monkeypatch):
    db, now = Database(), 1_700_000_000.0
    monkeypatch.delenv("CLIPFORGE_DAILY_AI_BUDGET_USD", raising=False)
    spend(db, 999, now)
    check_budget(db, 50, now)                                                    # no cap: allowed
    monkeypatch.setenv("CLIPFORGE_DAILY_AI_BUDGET_USD", "5")
    with pytest.raises(BudgetExceeded, match=r"\$5.00 would be exceeded \(\$999.00 spent today"):
        check_budget(db, 0.5, now)
    db2 = Database()
    spend(db2, 3.0, now)
    check_budget(db2, 2.0, now)                                                  # exactly at the cap is fine
    with pytest.raises(BudgetExceeded):
        check_budget(db2, 2.01, now)


def test_yesterdays_spend_does_not_count(monkeypatch):
    db, now = Database(), 1_700_000_000.0
    monkeypatch.setenv("CLIPFORGE_DAILY_AI_BUDGET_USD", "5")
    spend(db, 100, start_of_day(now) - 1)
    check_budget(db, 4.0, now)
    spend(db, 4.5, start_of_day(now) + 10)
    with pytest.raises(BudgetExceeded):
        check_budget(db, 1.0, now)


def test_bad_budget_value_is_reported_clearly(monkeypatch):
    monkeypatch.setenv("CLIPFORGE_DAILY_AI_BUDGET_USD", "five dollars")
    with pytest.raises(ValueError, match="must be a number of dollars"):
        daily_budget_usd()


def test_ai_clip_generation_is_refused_when_over_budget(monkeypatch, tmp_path):
    from app.llm import MockWriter
    from app.providers import MockProvider
    from app.storage import LocalStorage
    from app.storyboards import ServiceError, StoryboardService
    db = Database()
    svc = StoryboardService(db, LocalStorage(str(tmp_path)), MockWriter(), MockProvider())
    sb = svc.create({"description": "Launch", "preset": "social", "target_s": 8, "mode": "ai"})
    spend(db, 10.0, __import__("time").time())
    monkeypatch.setenv("CLIPFORGE_DAILY_AI_BUDGET_USD", "5")
    before = len(db.list_jobs())
    with pytest.raises(ServiceError, match="daily AI budget") as e:
        svc.generate_clips(sb["id"])
    assert e.value.status == 402 and len(db.list_jobs()) == before            # nothing was queued
    monkeypatch.delenv("CLIPFORGE_DAILY_AI_BUDGET_USD")
    assert svc.generate_clips(sb["id"])["queued"] > 0


# -- health ----------------------------------------------------------------------------------------------------------------
FILTERS = " T.. xfade  V->V\n ... ass  V->V\n"
ENCODERS = " V....D libx264  H.264\n"


def test_analyse_ffmpeg_good_and_each_kind_of_bad_install():
    ok = analyse_ffmpeg("ffmpeg version 6.1.1-3ubuntu5 Copyright", "ffprobe version 6.1.1", FILTERS, ENCODERS)
    assert ok["problems"] == [] and ok["ffmpeg"] == "6.1.1-3ubuntu5" and ok["ffprobe"] is True
    assert analyse_ffmpeg("ffmpeg version N-118000-gabc", "x", FILTERS, ENCODERS)["problems"] == []          # git builds
    assert "not found on PATH" in analyse_ffmpeg(None, None, "", "")["problems"][0]
    assert any("ffprobe" in p for p in analyse_ffmpeg("ffmpeg version 6.0", None, FILTERS, ENCODERS)["problems"])
    assert any("too old" in p for p in analyse_ffmpeg("ffmpeg version 4.4.2", "x", FILTERS, ENCODERS)["problems"])
    assert any("libx264" in p for p in analyse_ffmpeg("ffmpeg version 6.0", "x", FILTERS, "")["problems"])
    assert any("libass" in p for p in analyse_ffmpeg("ffmpeg version 6.0", "x", " T.. xfade V->V\n", ENCODERS)["problems"])
    assert any("xfade" in p for p in analyse_ffmpeg("ffmpeg version 6.0", "x", " ... ass V->V\n", ENCODERS)["problems"])


class Named:
    def __init__(self, name, model="m"):
        self.name, self.model = name, model


def test_health_report_on_this_machine(tmp_path, monkeypatch):
    monkeypatch.setenv("CLIPFORGE_BASIC_AUTH", "u:p")
    monkeypatch.setenv("GEMINI_API_KEY", "super-secret-key")
    out = report(Database(), tmp_path / "st", Named("mock"), Named("mock"))
    assert out["status"] == "ok" and out["problems"] == [] and out["storage"] == "writable" and out["database"] == "ok"
    assert out["password_protected"] is True and out["gemini_key_set"] is True
    assert "super-secret-key" not in json.dumps(out) and "u:p" not in json.dumps(out)       # never leaks secrets


def test_health_flags_a_missing_gemini_key_and_unwritable_storage(tmp_path, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    blocker = tmp_path / "file-not-folder"
    blocker.write_text("x")
    out = report(Database(), blocker / "sub", Named("gemini"), Named("mock"))
    assert out["status"] == "degraded"
    assert any("GEMINI_API_KEY is not set" in p for p in out["problems"]) and any("not writable" in p for p in out["problems"])


# -- which server starts -----------------------------------------------------------------------------------------------------
def test_server_choice():
    assert choose_server("auto", True, True)[0] == "fastapi"
    which, why = choose_server("auto", False, True)
    assert which == "devserver" and "fastapi not installed" in why and "pip install" in why
    assert choose_server("auto", True, False)[0] == "devserver"
    assert choose_server("devserver", True, True)[0] == "devserver"
    assert choose_server("", True, True)[0] == "fastapi"
    with pytest.raises(SystemExit, match="fastapi and uvicorn is not installed"):
        choose_server("fastapi", False, False)
    with pytest.raises(SystemExit, match="must be auto"):
        choose_server("flask", True, True)


# -- the real server, with and without a password --------------------------------------------------------------------------------
def start(tmp_path, **kw):
    server, _ = make_server(0, str(tmp_path / "st"), run_worker=False, **kw)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


def fetch(url, method="GET", auth=None, data=None):
    req = urllib.request.Request(url, method=method, data=data, headers={"Authorization": auth} if auth else {})
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, r.read(), dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read(), dict(e.headers)


def test_open_server_serves_health_and_editor(tmp_path):
    server, base = start(tmp_path, basic_auth="")
    try:
        status, body, _ = fetch(base + "/health")
        assert status == 200 and json.loads(body)["status"] == "ok" and json.loads(body)["password_protected"] is False
        assert fetch(base + "/editor/")[0] == 200 and fetch(base + "/presets")[0] == 200
    finally:
        server.shutdown()


def test_password_protected_server(tmp_path):
    server, base = start(tmp_path, basic_auth="demo:s3cret")
    try:
        status, _, headers = fetch(base + "/editor/")
        assert status == 401 and "Basic" in headers["WWW-Authenticate"]
        assert fetch(base + "/health")[0] == 200                                  # platform health checks need no password
        assert json.loads(fetch(base + "/health")[1])["password_protected"] is True
        assert fetch(base + "/editor/", auth=b("demo:wrong"))[0] == 401
        assert fetch(base + "/editor/", auth=b("demo:s3cret"))[0] == 200
        assert fetch(base + "/presets", auth=b("demo:s3cret"))[0] == 200
        # writing without the password is refused too, and the connection stays usable afterwards
        assert fetch(base + "/storyboards", "POST", data=b'{"description":"x"}')[0] == 401
        assert fetch(base + "/storyboards", "POST", auth=b("demo:s3cret"), data=b'{"description":"Tea shop"}')[0] == 201
        assert fetch(base + "/jobs")[0] == 401 and fetch(base + "/jobs", auth=b("demo:s3cret"))[0] == 200
    finally:
        server.shutdown()


def test_cors_origin_rules():
    from app.config import cors_origin
    assert cors_origin("https://a.app", None) is None
    assert cors_origin(None, "https://a.app") is None
    assert cors_origin("https://a.app", "https://a.app, https://b.app/") == "https://a.app"
    assert cors_origin("https://b.app", "https://a.app,https://b.app/") == "https://b.app"
    assert cors_origin("https://evil.app", "https://a.app") is None
    assert cors_origin("https://evil.app", "*") == "*"


def test_devserver_cors_preflight_and_headers(tmp_path, monkeypatch):
    import threading, urllib.request
    from app.devserver import make_server
    monkeypatch.setenv("CLIPFORGE_CORS_ORIGINS", "https://my-app.vercel.app")
    srv, _ = make_server(0, str(tmp_path / "st"), run_worker=False, basic_auth="u:p")
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        pre = urllib.request.urlopen(urllib.request.Request(base + "/jobs", method="OPTIONS",
                                     headers={"Origin": "https://my-app.vercel.app"}))
        assert pre.status == 204 and pre.headers["Access-Control-Allow-Origin"] == "https://my-app.vercel.app"
        assert "Authorization" in pre.headers["Access-Control-Allow-Headers"]
        ok = urllib.request.urlopen(urllib.request.Request(base + "/health", headers={"Origin": "https://my-app.vercel.app"}))
        assert ok.headers["Access-Control-Allow-Origin"] == "https://my-app.vercel.app"
        other = urllib.request.urlopen(urllib.request.Request(base + "/health", headers={"Origin": "https://evil.app"}))
        assert other.headers.get("Access-Control-Allow-Origin") is None
    finally:
        srv.shutdown()
