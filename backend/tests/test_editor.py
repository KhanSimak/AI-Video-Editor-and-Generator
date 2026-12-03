"""Browser tests for the editor: a real Chromium drives the real page against the real server
(app.devserver: same core code as the FastAPI app) and the real FFmpeg render engine."""
import json
import re
import subprocess
import threading
from pathlib import Path

import pytest

from app import timeline as tlmod
from app.devserver import make_server

EDITOR = Path(__file__).parent.parent / "app" / "static" / "editor"


def test_editor_option_lists_match_the_timeline_validator():
    js = (EDITOR / "editor.js").read_text()
    block = re.search(r"const OPTIONS = \{(.*?)\n\};", js, re.S).group(1)
    opts = {k: json.loads(v) for k, v in re.findall(r"(\w+): (\[[^\]]*\])", block)}
    assert opts["aspects"] == list(tlmod.ASPECTS)
    assert opts["resolutions"] == list(tlmod.RESOLUTIONS)
    assert opts["fps"] == list(tlmod.FPS_CHOICES)
    assert opts["motions"] == list(tlmod.MOTIONS)
    assert opts["fits"] == list(tlmod.FITS)
    assert opts["transitions"] == list(tlmod.TRANSITIONS)
    assert opts["positions"] == list(tlmod.POSITIONS)
    assert opts["logoPositions"] == list(tlmod.LOGO_POSITIONS)


sync_api = pytest.importorskip("playwright.sync_api")


def ff(*a):
    subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", *a], check=True)


@pytest.fixture(scope="module")
def media(tmp_path_factory):
    d = tmp_path_factory.mktemp("media")
    ff("-f", "lavfi", "-i", "testsrc2=s=1280x720", "-frames:v", "1", str(d / "house.png"))
    ff("-f", "lavfi", "-i", "color=c=teal:s=720x1280", "-frames:v", "1", str(d / "kitchen.png"))
    ff("-f", "lavfi", "-i", "color=c=yellow:s=240x100", "-frames:v", "1", str(d / "logo.png"))
    ff("-f", "lavfi", "-i", "testsrc=size=640x360:rate=24:duration=3", "-c:v", "libx264",
       "-pix_fmt", "yuv420p", str(d / "walk.mp4"))
    ff("-f", "lavfi", "-i", "sine=frequency=440:duration=4", str(d / "song.wav"))
    (d / "evil.exe").write_bytes(b"MZ")
    return d


@pytest.fixture()
def app(tmp_path):
    server, _ = make_server(0, str(tmp_path / "storage"))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}", tmp_path
    server.shutdown()


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as p:
        b = p.chromium.launch()
        yield b
        b.close()


@pytest.fixture()
def page(browser, app):
    ctx = browser.new_context(viewport={"width": 1400, "height": 900}, accept_downloads=True)
    pg = ctx.new_page()
    errors = []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto(app[0] + "/editor/")
    yield pg
    assert errors == [], f"JavaScript errors in the page: {errors}"
    ctx.close()


def tl(page):
    return page.evaluate("window.__clipforge.state.tl")


def upload(page, media, *names):
    page.set_input_files("#upload-input", [str(media / n) for n in names])
    page.wait_for_function(f"document.querySelectorAll('.asset').length >= {len(names)}")


def add_clip(page, name):
    page.locator(".asset", has_text=name).locator("[data-act=add]").click()


def status(page):
    return page.inner_text("#status")


def wait_ready(page):
    page.wait_for_function("document.querySelector('#status').textContent.startsWith('✓')")


def test_root_redirects_to_editor_and_empty_state(page):
    assert "Add some media" in status(page)
    assert page.is_disabled("#btn-preview") and page.is_disabled("#btn-final")


def test_upload_classifies_files_and_rejects_bad_ones(page, media):
    upload(page, media, "house.png", "walk.mp4", "song.wav")
    cards = page.locator(".asset")
    assert cards.filter(has_text="house.png").locator("[data-act=logo]").count() == 1
    assert cards.filter(has_text="walk.mp4").locator("[data-act=add]").count() == 1
    assert cards.filter(has_text="song.wav").locator("[data-act=music]").count() == 1
    page.set_input_files("#upload-input", str(media / "evil.exe"))
    page.wait_for_function("document.querySelector('#status').textContent.includes('not supported')")
    assert page.locator(".asset").count() == 3


def test_build_edit_reorder_and_render_a_video(page, media, app):
    upload(page, media, "house.png", "kitchen.png", "walk.mp4", "song.wav", "logo.png")
    add_clip(page, "house.png")
    add_clip(page, "kitchen.png")
    wait_ready(page)
    clips = tl(page)["clips"]
    assert [c["type"] for c in clips] == ["image", "image"] and clips[0]["motion"] == "zoom_in"

    # inspector edits the selected clip (clip 2 is selected after adding)
    page.fill("#inspector input[type=number] >> nth=0", "5")
    page.select_option("#inspector select >> nth=0", "pan_left")
    page.select_option("#inspector select >> nth=2", "fade")            # transition type
    wait_ready(page)
    c2 = tl(page)["clips"][1]
    assert (c2["duration_s"], c2["motion"], c2["transition_in"]) == (5, "pan_left", {"type": "fade", "duration_s": 0.5})

    # drag clip 2 onto clip 1: order swaps and the first clip loses its transition
    page.locator(".block[data-kind=clip][data-i='1']").drag_to(page.locator(".block[data-kind=clip][data-i='0']"))
    clips = tl(page)["clips"]
    assert clips[0]["motion"] == "pan_left" and "transition_in" not in clips[0]
    assert clips[1]["motion"] == "zoom_in"
    # buttons do the same thing (keyboard / touch friendly)
    page.locator(".block[data-kind=clip][data-i='0']").click()
    page.click("[data-act=right]")
    assert tl(page)["clips"][1]["motion"] == "pan_left"

    # a video clip, a title, a caption, music and a logo
    add_clip(page, "walk.mp4")
    assert tl(page)["clips"][2] == {"type": "video", "src": tl(page)["clips"][2]["src"], "fit": "cover"}
    page.click("#btn-add-text")
    page.fill("#inspector textarea", "OPEN HOUSE")
    page.click("#btn-add-caption")
    page.fill("#inspector textarea", "Sat 2-4pm")
    page.select_option("[data-field=music]", index=1)
    page.select_option("[data-field=logo]", index=1)
    wait_ready(page)
    doc = tl(page)
    assert doc["texts"][0]["text"] == "OPEN HOUSE" and doc["captions"][0]["text"] == "Sat 2-4pm"
    assert doc["music"]["src"].endswith(".wav") and doc["logo"]["src"].endswith(".png")
    assert page.locator(".block.text").count() == 1 and page.locator(".block.caption").count() == 1

    # preview render comes back as a playable 480p video of the right length
    page.click("#btn-preview")
    page.wait_for_selector(".preview-wrap.ready", timeout=90000)
    page.wait_for_function("document.querySelector('#player').readyState >= 1")
    job = page.get_attribute(".preview-wrap", "data-job")
    info = json.loads(subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=width,height:format=duration", "-of", "json",
         "-i", f"{app[0]}/jobs/{job}/video"], capture_output=True, text=True).stdout)
    dur = float(info["format"]["duration"])
    video = [s for s in info["streams"] if "width" in s][0]
    assert (video["width"], video["height"]) == (480, 854)          # 9:16 preview, 480 px short side
    assert abs(dur - page.evaluate("document.querySelector('#player').duration")) < 0.3
    assert dur == pytest.approx(12.0, abs=0.3)   # 5 s + 4 s + 3 s; the only transition moved to the front and was dropped
    page.screenshot(path=str(app[1] / "editor.png"))


def test_server_validation_errors_show_up_and_block_rendering(page, media):
    upload(page, media, "house.png", "kitchen.png")
    add_clip(page, "house.png")
    add_clip(page, "kitchen.png")
    page.select_option("#inspector select >> nth=2", "fade")
    page.fill("#inspector input[type=number] >> nth=1", "9")        # out of range: the server explains why
    page.wait_for_function("document.querySelector('#status').classList.contains('bad')")
    assert "must be between 0.1 and 3.0" in status(page)
    assert page.is_disabled("#btn-preview")
    page.fill("#inspector input[type=number] >> nth=1", "0.5")
    wait_ready(page)
    assert page.is_enabled("#btn-preview")


def test_text_bars_can_be_dragged_and_resized_on_the_timeline(page, media):
    upload(page, media, "house.png")
    add_clip(page, "house.png")
    page.click("#btn-add-text")
    bar = page.locator(".block.text")
    box = bar.bounding_box()
    page.mouse.move(box["x"] + 20, box["y"] + 10)
    page.mouse.down()
    page.mouse.move(box["x"] + 20 + 48, box["y"] + 10, steps=5)       # 48 px at 24 px/s = 2 s later
    page.mouse.up()
    t = tl(page)["texts"][0]
    assert t["start_s"] == pytest.approx(2.0, abs=0.2) and t["end_s"] == pytest.approx(5.0, abs=0.2)
    box = page.locator(".block.text").bounding_box()
    page.mouse.move(box["x"] + box["width"] - 3, box["y"] + 10)
    page.mouse.down()
    page.mouse.move(box["x"] + box["width"] - 3 + 24, box["y"] + 10, steps=5)  # one more second
    page.mouse.up()
    assert tl(page)["texts"][0]["end_s"] == pytest.approx(6.0, abs=0.2)


def test_delete_key_and_overlapping_titles_get_lanes(page, media):
    upload(page, media, "house.png")
    add_clip(page, "house.png")
    page.click("#btn-add-text"); page.click("#btn-add-text")          # both 0-3 s: must not hide each other
    tops = page.locator(".block.text").evaluate_all("els => els.map(e => e.style.top)")
    assert len(set(tops)) == 2
    page.locator(".block.text >> nth=0").click()
    page.keyboard.press("Delete")
    assert len(tl(page)["texts"]) == 1


def test_project_survives_reload_and_export_import_roundtrip(page, media, app):
    upload(page, media, "house.png", "kitchen.png")
    add_clip(page, "house.png"); add_clip(page, "kitchen.png")
    page.select_option("#aspect", "16:9")
    page.select_option("#fps", "24")
    page.reload()
    page.wait_for_selector(".block[data-kind=clip]")
    assert tl(page)["aspect_ratio"] == "16:9" and tl(page)["fps"] == 24 and len(tl(page)["clips"]) == 2
    with page.expect_download() as dl:
        page.click("#btn-export")
    exported = json.loads(Path(dl.value.path()).read_text())
    assert exported["aspect_ratio"] == "16:9" and "music" not in exported and len(exported["clips"]) == 2
    page.once("dialog", lambda d: d.accept())
    page.click("#btn-new")
    assert tl(page)["clips"] == []
    f = app[1] / "t.json"
    f.write_text(json.dumps({"timeline": exported}))
    page.set_input_files("#import-file", str(f))
    page.wait_for_selector(".block[data-kind=clip]")
    assert len(tl(page)["clips"]) == 2


def test_api_rejects_bad_requests(app):
    import urllib.error
    import urllib.request
    base = app[0]

    def post(path, data):
        req = urllib.request.Request(base + path, data=json.dumps(data).encode(), method="POST",
                                     headers={"content-type": "application/json"})
        try:
            return urllib.request.urlopen(req).status, None
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())["detail"]
    code, detail = post("/renders", {"timeline": {"clips": []}})
    assert code == 422 and "at least one clip" in detail
    assert json.load(urllib.request.urlopen(urllib.request.Request(
        base + "/timelines/validate", data=json.dumps({"timeline": {"clips": []}}).encode(), method="POST")))["ok"] is False
