"""Browser test of the Create dialog: quick one-click flow, and the scene editor behind "Edit scenes first"."""
import json
import threading
import urllib.request

import pytest

pytest.importorskip("playwright.sync_api")
from playwright.sync_api import sync_playwright  # noqa: E402

from app.devserver import make_server  # noqa: E402
from tests.test_editor import ff  # noqa: E402


@pytest.fixture(scope="module")
def media(tmp_path_factory):
    d = tmp_path_factory.mktemp("cmedia")
    for i, c in enumerate(["red", "green", "blue"]):
        ff("-f", "lavfi", "-i", f"testsrc2=s=1280x720:rate=1,hue=h={i * 90}", "-frames:v", "1", str(d / f"room{i}.png"))
    return d


@pytest.fixture()
def app(tmp_path):
    server, _ = make_server(0, str(tmp_path / "storage"))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as p:
        b = p.chromium.launch()
        yield b
        b.close()


@pytest.fixture()
def page(browser, app, media):
    ctx = browser.new_context(viewport={"width": 1400, "height": 900})
    pg = ctx.new_page()
    errors = []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto(app + "/editor/")
    pg.set_input_files("#upload-input", [str(media / f"room{i}.png") for i in range(3)])
    pg.wait_for_function("document.querySelectorAll('.asset').length >= 3")
    yield pg
    assert errors == [], errors
    ctx.close()


def get(app, path):
    return json.load(urllib.request.urlopen(app + path))


def tl(page):
    return page.evaluate("window.__clipforge.state.tl")


def write_storyboard(page, text="Sunny 3-bedroom villa with a pool in Goa", preset="real_estate"):
    page.click("#btn-create")
    page.wait_for_selector(".preset")
    assert page.locator(".preset").count() == 4
    page.click(f".preset[data-preset={preset}]")
    page.fill("#brief-text", text)
    page.click("#brief-edit")                                         # the scene editor; #brief-go is the one-click path
    page.wait_for_selector(".scene")


def test_brief_needs_a_description(page):
    page.click("#btn-create")
    page.wait_for_selector(".preset")
    assert page.is_disabled("#brief-go") and page.is_disabled("#brief-edit")
    page.fill("#brief-text", "x")
    assert page.is_enabled("#brief-go") and page.is_enabled("#brief-edit")
    page.fill("#brief-text", "   ")
    assert page.is_disabled("#brief-go") and page.is_disabled("#brief-edit")
    assert page.locator(".pick input:checked").count() == 3         # uploaded photos are pre-selected


def test_brief_to_rendered_video_in_standard_mode(page, app):
    write_storyboard(page)
    assert page.locator(".scene").count() == 3
    assert page.input_value(".scene >> nth=0 >> .sc-caption") == "Welcome home"
    assert "Real estate · 16:9 · 3 scenes · 15s" in page.inner_text("#sb-summary")
    assert page.locator(".scene .sthumb[src]").count() == 3          # every scene got a photo

    # edit text without losing the field, reorder, rewrite with a hint, add and delete scenes
    page.fill(".scene >> nth=0 >> .sc-caption", "Your private paradise")
    page.press(".scene >> nth=0 >> .sc-caption", "Tab")
    page.wait_for_function("window.fetch('/storyboards').then(r => r.json()).then(l => l.length === 1)")
    sid = get(app, "/storyboards")[0]["id"]
    assert get(app, f"/storyboards/{sid}")["scenes"][0]["caption"] == "Your private paradise"
    page.click(".scene >> nth=0 >> [data-act=down]")
    page.wait_for_function("document.querySelector('.scene .sc-caption').value !== 'Your private paradise'")
    assert page.input_value(".scene >> nth=1 >> .sc-caption") == "Your private paradise"
    page.fill(".scene >> nth=2 >> .hint-in", "mention the pool")
    before = page.input_value(".scene >> nth=2 >> .sc-caption")
    page.click(".scene >> nth=2 >> [data-act=regen]")
    page.wait_for_function(f"document.querySelectorAll('.sc-caption')[2].value !== {json.dumps(before)}")
    assert "mention the pool" in get(app, f"/storyboards/{sid}")["scenes"][2]["visual_prompt"]

    page.click(".scene >> nth=0 >> [data-act=add]")                  # a scene without a photo
    page.wait_for_selector(".scene >> nth=3")
    page.click("#build")
    page.wait_for_function("document.querySelector('#create-error').textContent.includes('no photo')")
    assert page.locator("dialog[open]").count() == 1                 # stays open and explains
    page.click(".scene >> nth=1 >> [data-act=del]")
    page.wait_for_function("document.querySelectorAll('.scene').length === 3")

    page.click("#build")
    page.wait_for_selector("dialog[open]", state="detached")
    doc = tl(page)
    assert doc["aspect_ratio"] == "16:9" and len(doc["clips"]) == 3
    assert doc["clips"][1]["transition_in"]["type"] == "dissolve"
    assert any(t["position"] == "top" for t in doc["texts"])
    page.wait_for_function("document.querySelector('#status').textContent.startsWith('✓')")
    assert page.locator(".block[data-kind=clip]").count() == 3

    page.click("#btn-preview")
    page.wait_for_selector(".preview-wrap.ready", timeout=90000)
    page.wait_for_function("document.querySelector('#player').readyState >= 1")
    assert page.evaluate("document.querySelector('#player').duration") == pytest.approx(5 * 3 - 0.8 * 2, abs=0.4)


def test_ai_mode_generates_clips_then_builds(page, app):
    write_storyboard(page, "Launch of our budgeting app", preset="social")
    page.select_option("#sb-mode", "ai")
    page.wait_for_selector("#gen-clips")
    assert page.is_disabled("#build")                                 # nothing to build until clips exist
    assert "$" in page.inner_text("#gen-clips")                       # the cost is shown before you commit
    page.once("dialog", lambda d: d.accept())      # confirm the cost prompt
    page.click("#gen-clips")
    page.wait_for_selector(".chip.running, .chip.queued, .chip.done")
    page.wait_for_function("!document.querySelector('#build').disabled", timeout=60000)
    assert page.locator(".chip.done").count() == page.locator(".scene").count()
    page.click("#build")
    page.wait_for_selector("dialog[open]", state="detached")
    doc = tl(page)
    assert doc["aspect_ratio"] == "9:16" and all(c["type"] == "video" for c in doc["clips"])


def test_ai_mode_with_an_unsupported_aspect_ratio_explains_itself(page):
    write_storyboard(page, "Running shoes", preset="ecommerce")      # 4:5, which the video model cannot make
    page.select_option("#sb-mode", "ai")
    page.wait_for_selector(".create-error:has-text('aspect')")
    assert page.locator("#gen-clips").count() == 0


# ---------------------------------------------------------------- quick create (one click)
def test_one_click_makes_a_video_from_photos(page):
    page.click("#btn-create")
    page.wait_for_selector(".preset")
    assert page.locator("#brief-len, .seg").count() == 0              # photos set the length, so no length picker
    assert "free" in page.inner_text("#photo-note").lower()
    page.click(".preset[data-preset=social]")
    page.click(".ex >> nth=0")                                        # an example fills the box
    assert page.input_value("#brief-text") != ""
    page.click("#brief-go")
    page.wait_for_selector("dialog[open]", state="detached", timeout=60000)
    doc = tl(page)
    assert doc["aspect_ratio"] == "9:16" and len(doc["clips"]) == 3 and all(c["type"] == "image" for c in doc["clips"])
    page.wait_for_function("document.querySelector('#status').textContent.startsWith('✓')")


def test_one_click_with_ai_clips_asks_about_cost_then_builds(page):
    page.click("#btn-create")
    page.wait_for_selector(".preset")
    page.click(".preset[data-preset=social]")
    page.fill("#brief-text", "Launch of our budgeting app")
    page.click("details.more summary")
    page.select_option("#brief-mode", "ai")
    assert page.locator(".seg-b").count() == 4                        # length choice appears for AI
    seen = []
    page.once("dialog", lambda d: (seen.append(d.message), d.accept()))
    page.click("#brief-go")
    page.wait_for_selector("dialog[open]", state="detached", timeout=60000)
    assert seen and "$" in seen[0] and "estimate" in seen[0]
    assert all(c["type"] == "video" for c in tl(page)["clips"])


def test_declining_the_cost_keeps_the_storyboard(page):
    page.click("#btn-create")
    page.wait_for_selector(".preset")
    page.click(".preset[data-preset=social]")
    page.fill("#brief-text", "Launch of our budgeting app")
    page.click("details.more summary")
    page.select_option("#brief-mode", "ai")
    page.once("dialog", lambda d: d.dismiss())
    page.click("#brief-go")
    page.wait_for_selector(".scene")                                  # nothing was spent; the scenes are there to review
    assert page.locator("dialog[open]").count() == 1


def test_one_click_failure_lands_in_the_scene_editor_with_the_reason(page):
    page.click("#btn-create")
    page.wait_for_selector(".preset")
    page.click(".preset[data-preset=ecommerce]")                      # 4:5, which the video model cannot make
    page.fill("#brief-text", "Running shoes")
    page.click("details.more summary")
    page.select_option("#brief-mode", "ai")
    page.click("#brief-go")
    page.wait_for_selector(".create-error:has-text('aspect')")
    assert page.locator(".scene").count() >= 1 and page.locator("dialog[open]").count() == 1


def test_no_photos_explains_and_offers_upload(browser, app):
    ctx = browser.new_context(viewport={"width": 1400, "height": 900})
    pg = ctx.new_page()
    pg.goto(app + "/editor/")
    pg.click("#btn-create")
    pg.wait_for_selector(".preset")
    assert "No photos yet" in pg.inner_text("#photo-note") and pg.locator("#brief-upload").count() == 1
    assert pg.locator(".seg-b").count() == 4                          # no photos means AI, so length is offered
    ctx.close()


def test_photos_uploaded_while_the_dialog_is_open_are_ticked_automatically(browser, app, media):
    ctx = browser.new_context(viewport={"width": 1400, "height": 900})
    pg = ctx.new_page()
    pg.goto(app + "/editor/")
    pg.click("#btn-create")
    pg.wait_for_selector("#brief-upload")
    pg.set_input_files("#upload-input", [str(media / "room0.png"), str(media / "room1.png")])
    pg.wait_for_selector(".pick input:checked >> nth=1")
    assert pg.locator("#brief-upload").count() == 0 and "2 photos" in pg.inner_text("#photo-note")
    assert pg.locator(".seg-b").count() == 0                          # now free mode: length picker disappears
    ctx.close()


def test_uploading_a_video_works_and_quick_create_explains_it_uses_photos(browser, app, media, tmp_path):
    import subprocess
    mp4 = tmp_path / "holiday.mp4"
    subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=320x240:rate=25:duration=2",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", str(mp4)], check=True)
    avi = tmp_path / "old.avi"
    subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=320x240:rate=25:duration=2",
                    str(avi)], check=True)
    ctx = browser.new_context(viewport={"width": 1400, "height": 900})
    pg = ctx.new_page()
    pg.goto(app + "/editor/")
    pg.set_input_files("#upload-input", [str(mp4), str(avi)])        # both are videos; .avi used to be refused
    pg.wait_for_selector(".asset:has-text('old.avi')")
    assert pg.locator(".asset:has-text('video')").count() == 2
    pg.click("#btn-create")
    pg.wait_for_selector("#photo-note")
    note = pg.inner_text("#photo-note")
    assert "2 videos in your library" in note and "+ Clip" in note   # no more silent "No photos yet"
    assert pg.locator(".pick input").count() == 0
    ctx.close()
