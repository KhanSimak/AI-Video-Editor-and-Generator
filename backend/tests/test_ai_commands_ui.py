"""Browser test of the AI command bar and undo/redo, in real Chromium against the real server."""
import threading

import pytest

pytest.importorskip("playwright.sync_api")
from playwright.sync_api import sync_playwright  # noqa: E402

from app.devserver import make_server  # noqa: E402
from tests.test_editor import ff  # noqa: E402


@pytest.fixture(scope="module")
def media(tmp_path_factory):
    d = tmp_path_factory.mktemp("amedia")
    for i in range(3):
        ff("-f", "lavfi", "-i", f"testsrc2=s=1280x720:rate=1,hue=h={i * 100}", "-frames:v", "1", str(d / f"p{i}.png"))
    ff("-f", "lavfi", "-i", "sine=frequency=440:duration=3", str(d / "song.wav"))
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
    ctx = browser.new_context(viewport={"width": 1400, "height": 950})
    pg = ctx.new_page()
    errors = []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto(app + "/editor/")
    pg.set_input_files("#upload-input", [str(media / n) for n in ("p0.png", "p1.png", "p2.png", "song.wav")])
    pg.wait_for_function("document.querySelectorAll('.asset').length >= 4")
    for n in ("p0.png", "p1.png", "p2.png"):
        pg.locator(".asset", has_text=n).locator("[data-act=add]").click()
    pg.locator(".asset", has_text="song.wav").locator("[data-act=music]").click()
    pg.wait_for_function("document.querySelector('#status').textContent.startsWith('✓')")
    yield pg
    assert errors == [], errors
    ctx.close()


def tl(page):
    return page.evaluate("window.__clipforge.state.tl")


def command(page, text):
    page.fill("#ai-text", text)
    page.click("#ai-go")
    page.wait_for_function("document.querySelector('#ai-result').textContent.length > 0 && !document.querySelector('#ai-result').textContent.startsWith('Thinking')")


def durations(page):
    return [c["duration_s"] for c in tl(page)["clips"]]


def test_command_changes_the_timeline_lists_changes_and_can_be_undone(page):
    assert durations(page) == [4, 4, 4]
    command(page, "make clip 1 shorter by 1 second")
    assert durations(page) == [3, 4, 4]
    assert "Clip 1: duration 4 → 3s" in page.inner_text("#ai-result") and page.input_value("#ai-text") == ""
    page.wait_for_function("document.querySelector('#status').textContent.includes('Ready')")
    page.click("#ai-result .undo-link")
    assert durations(page) == [4, 4, 4] and page.inner_text("#ai-result") == "Undone."
    page.click("#btn-redo")
    assert durations(page) == [3, 4, 4]


def test_several_changes_are_one_undo_step_and_the_ui_follows(page):
    command(page, 'add a title "Summer Sale" at the start and use dissolve transitions and lower the music')
    t = tl(page)
    assert t["texts"][-1]["text"] == "Summer Sale" and t["clips"][1]["transition_in"]["type"] == "dissolve" and t["music"]["volume"] == 0.12
    assert page.locator(".block.text").count() == 1                              # the timeline redrew
    assert page.locator("#ai-result li").count() >= 3
    page.click("#btn-undo")
    t = tl(page)
    assert t["texts"] == [] and "transition_in" not in t["clips"][1] and t["music"]["volume"] == 0.25 and page.locator(".block.text").count() == 0


def test_unsupported_and_failing_commands_leave_everything_alone(page):
    before = tl(page)
    command(page, "make it more cinematic")
    assert "I didn't understand" in page.inner_text("#ai-result") and tl(page) == before
    assert page.is_enabled("#btn-undo")                                            # only the setup steps are in history
    n_before = page.evaluate("document.querySelectorAll('.block[data-kind=clip]').length")
    command(page, "remove clip 9")
    assert page.locator("#ai-result.bad").count() == 1 and "no clip 9" in page.inner_text("#ai-result")
    assert tl(page) == before and page.locator(".block[data-kind=clip]").count() == n_before
    command(page, "add a title")
    assert "What should the title say" in page.inner_text("#ai-result")
    page.fill("#ai-text", "")
    page.click("#ai-go")                                                           # empty input does nothing
    assert tl(page) == before


def test_example_chips_fill_the_box(page):
    page.click("#ai-chips button >> text=Make it vertical")
    assert page.input_value("#ai-text") == "Make it vertical"
    page.click("#ai-go")
    page.wait_for_function("window.__clipforge.state.tl.aspect_ratio === '9:16'")
    assert page.input_value("#aspect") == "9:16"


def test_undo_redo_for_manual_edits_and_keyboard_shortcuts(page):
    assert page.is_enabled("#btn-undo") and page.is_disabled("#btn-redo")
    page.click("#btn-add-text")
    assert len(tl(page)["texts"]) == 1
    page.click("body", position={"x": 5, "y": 400})                                 # focus nothing in particular
    page.keyboard.press("Control+z")
    assert tl(page)["texts"] == [] and page.is_enabled("#btn-redo")
    page.keyboard.press("Control+Shift+z")
    assert len(tl(page)["texts"]) == 1
    page.keyboard.press("Control+z")
    page.keyboard.press("Control+z")                                                # back past the last-added clip
    assert len(tl(page)["clips"]) <= 3
    # a new edit after undo clears the redo stack
    page.click("#btn-add-text")
    assert page.is_disabled("#btn-redo")


def test_typing_in_a_field_is_one_undo_step_and_dragging_a_bar_is_undoable(page):
    page.click(".block[data-kind=clip][data-i='0']")
    field = page.locator("#inspector input[type=number]").first
    field.fill("6"); field.fill("7"); field.fill("8")                              # three quick edits...
    assert durations(page)[0] == 8
    page.click("#btn-undo")
    assert durations(page)[0] == 4                                                  # ...one undo
    page.click("#btn-add-text")
    box = page.locator(".block.text").bounding_box()
    page.mouse.move(box["x"] + 20, box["y"] + 10); page.mouse.down()
    page.mouse.move(box["x"] + 20 + 72, box["y"] + 10, steps=4); page.mouse.up()
    assert tl(page)["texts"][0]["start_s"] > 2
    page.click("#btn-undo")
    assert tl(page)["texts"][0]["start_s"] == 0


def test_an_ai_edited_timeline_still_renders(page):
    command(page, "make it vertical and remove the music and add a title \"Hello\"")
    page.wait_for_function("document.querySelector('#status').textContent.startsWith('✓')")
    page.click("#btn-preview")
    page.wait_for_selector(".preview-wrap.ready", timeout=90000)
    page.wait_for_function("document.querySelector('#player').readyState >= 1")
    assert page.evaluate("[document.querySelector('#player').videoWidth, document.querySelector('#player').videoHeight]") == [480, 854]
