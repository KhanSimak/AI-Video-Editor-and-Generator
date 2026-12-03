"""Browser tests for the playhead, split, trim handle, thumbnails and the stale-preview badge."""
import pytest

pytest.importorskip("playwright.sync_api")
from test_editor import add_clip, app, browser, media, page, tl, upload, wait_ready  # noqa: E402,F401


def two_clips(page, media):
    upload(page, media, "house.png", "walk.mp4")
    add_clip(page, "house.png")        # 4 s photo
    add_clip(page, "walk.mp4")         # 3 s video
    wait_ready(page)


def test_clicking_the_ruler_moves_the_playhead(page, media):
    two_clips(page, media)
    box = page.locator("#tl").bounding_box()
    pps = page.evaluate("Number(document.querySelector('#zoom').value)")
    page.mouse.click(box["x"] + 2.0 * pps, box["y"] + 8)
    assert abs(page.evaluate("window.__clipforge.state.ph") - 2.0) < 0.1
    assert page.locator("#playhead").count() == 1


def test_split_a_photo_keeps_total_length_and_undo_restores(page, media):
    two_clips(page, media)
    page.evaluate("window.__clipforge.setPlayhead(1.5)")
    page.click("#btn-split")
    clips = tl(page)["clips"]
    assert [c.get("duration_s") for c in clips[:2]] == [1.5, 2.5]
    assert len(clips) == 3 and clips[1]["src"] == clips[0]["src"]
    page.keyboard.press("Control+z")
    assert len(tl(page)["clips"]) == 2


def test_split_a_video_advances_the_trim_start(page, media):
    two_clips(page, media)
    page.evaluate("window.__clipforge.setPlayhead(5.5)")          # 4 s photo, then the video: 1.5 s into it
    page.click("#btn-split")
    clips = tl(page)["clips"]
    assert len(clips) == 3
    assert clips[1]["duration_s"] == 1.5 and clips[2]["duration_s"] == 1.5
    assert clips[2]["trim_start_s"] == pytest.approx(1.5)


def test_split_refuses_a_tiny_piece_and_explains(page, media):
    two_clips(page, media)
    page.evaluate("window.__clipforge.setPlayhead(0.2)")
    page.click("#btn-split")
    assert len(tl(page)["clips"]) == 2
    assert "0.5" in page.inner_text("#status")


def test_dragging_the_right_edge_changes_the_length(page, media):
    two_clips(page, media)
    handle = page.locator('.block.image [data-handle="trim"]')
    b = handle.bounding_box()
    pps = page.evaluate("Number(document.querySelector('#zoom').value)")
    page.mouse.move(b["x"] + 3, b["y"] + 10)
    page.mouse.down()
    page.mouse.move(b["x"] + 3 - 2 * pps, b["y"] + 10, steps=5)
    page.mouse.up()
    assert tl(page)["clips"][0]["duration_s"] == pytest.approx(2.0, abs=0.2)
    page.keyboard.press("Control+z")
    assert tl(page)["clips"][0]["duration_s"] == 4


def test_photo_blocks_show_a_thumbnail(page, media):
    two_clips(page, media)
    style = page.locator(".block.image").first.get_attribute("style")
    assert "/assets/" in style and "/file" in style


def test_preview_goes_stale_after_an_edit(page, media):
    two_clips(page, media)
    page.click("#btn-preview")
    page.wait_for_function("document.querySelector('.preview-wrap').classList.contains('ready')", timeout=60000)
    assert page.locator("#stale").is_hidden()
    page.evaluate("window.__clipforge.update(t => { t.clips[0].duration_s = 3 })")
    assert page.locator("#stale").is_visible()
