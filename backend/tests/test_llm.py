"""LLM layer: mock writer, Gemini text client (HTTP faked) and the prompting wrapper."""
import json

import pytest

from app.llm import Brief, GeminiClient, LLMError, LLMWriter, MockWriter, get_writer, plan_scene_count
from app.llm.gemini import URL, parse_json_reply
from app.presets import get_preset

RE = get_preset("real_estate")


def brief(n=4, photos=0, desc="Sunny 3-bedroom villa with a pool in Goa"):
    return Brief(desc, RE, n, 30, photos)


def reply(obj):
    return {"candidates": [{"content": {"parts": [{"text": obj if isinstance(obj, str) else json.dumps(obj)}]}}]}


GOOD = {"title": "T", "scenes": [{"title": "a", "caption": "hello", "visual_prompt": "v", "duration_s": 4, "photo_index": None}]}


def test_scene_count_rules():
    assert plan_scene_count(RE, 30, 5) == 5                    # one scene per photo
    assert plan_scene_count(RE, 30, 50) == 20                  # capped
    assert plan_scene_count(RE, 30, 0) == 6                    # 30 s / 5 s per scene
    assert plan_scene_count(RE, 5, 0) == 3                     # never fewer than three


def test_mock_writer_follows_the_preset_and_ends_on_the_call_to_action():
    out = MockWriter().write_storyboard(brief(n=4, photos=2))
    caps = [s["caption"] for s in out["scenes"]]
    assert len(caps) == 4 and caps[-1] == RE.beats[-1][0] and caps[0] == RE.beats[0][0]
    assert [s["photo_index"] for s in out["scenes"]] == [0, 1, None, None]
    assert out == MockWriter().write_storyboard(brief(n=4, photos=2))      # deterministic
    assert out["title"] == "Sunny 3-bedroom villa with a pool"
    dangling = MockWriter().write_storyboard(brief(desc="3 bedroom villa in Goa with a private pool"))
    assert dangling["title"] == "3 bedroom villa in Goa"                      # no title ending in "with"
    assert len(MockWriter().write_storyboard(brief(n=9))["scenes"]) == 9      # more scenes than beats still works


def test_mock_rewrite_changes_the_text_and_keeps_the_rest():
    b = brief()
    scenes = MockWriter().write_storyboard(b)["scenes"]
    new = MockWriter().rewrite_scene(b, scenes, 1, "show the garden")
    assert new["caption"] != scenes[1]["caption"] and "show the garden" in new["visual_prompt"]
    assert new["duration_s"] == scenes[1]["duration_s"]
    again = MockWriter().rewrite_scene(b, [scenes[0], {**scenes[1], "visual_prompt": new["visual_prompt"]}] + scenes[2:], 1, "show the garden")
    assert again["visual_prompt"].count("show the garden") == 1            # instructions do not pile up


def test_gemini_client_request_and_reply():
    sent = []

    def fake(url, headers, payload, timeout):
        sent.append((url, headers, payload))
        return reply(GOOD)
    out = GeminiClient("KEY", "some-model", http_post=fake).complete_json("SYS", "USER")
    url, headers, payload = sent[0]
    assert out == GOOD and url == URL.format(model="some-model") and headers["x-goog-api-key"] == "KEY"
    assert payload["systemInstruction"]["parts"][0]["text"] == "SYS"
    assert payload["contents"][0]["parts"][0]["text"] == "USER"
    assert payload["generationConfig"]["responseMimeType"] == "application/json"


def test_gemini_reply_parsing_and_errors():
    assert parse_json_reply(reply("```json\n" + json.dumps(GOOD) + "\n```")) == GOOD       # code fences are tolerated
    with pytest.raises(LLMError, match="blocked") as e:
        parse_json_reply({"promptFeedback": {"blockReason": "SAFETY"}})
    assert e.value.retryable is False
    for bad in ({}, {"candidates": []}, reply(""), {"candidates": [{"content": {"parts": []}, "finishReason": "MAX_TOKENS"}]}):
        with pytest.raises(LLMError):
            parse_json_reply(bad)
    with pytest.raises(LLMError, match="valid JSON") as e:
        parse_json_reply(reply("not json"))
    assert e.value.retryable is True
    with pytest.raises(LLMError, match="not an object"):
        parse_json_reply(reply("[1, 2]"))
    with pytest.raises(LLMError, match="GEMINI_API_KEY"):
        GeminiClient("")


class Scripted:
    name, model = "fake", "fake-1"

    def __init__(self, *answers):
        self.answers, self.calls = list(answers), []

    def complete_json(self, system, user):
        self.calls.append((system, user))
        a = self.answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a


def test_writer_prompt_contains_the_preset_the_photos_and_the_brief():
    client = Scripted(GOOD)
    LLMWriter(client).write_storyboard(brief(n=3, photos=3))
    system, user = client.calls[0]
    assert RE.tone in system and "3 photos" in system and "Welcome home" in system
    assert "Sunny 3-bedroom villa" in user and "exactly 3 scenes" in user
    client = Scripted(GOOD)
    LLMWriter(client).write_storyboard(brief(n=3, photos=0))
    assert "No photos were supplied" in client.calls[0][0]


def test_writer_asks_again_once_when_the_shape_is_wrong_then_gives_up():
    ok = LLMWriter(Scripted({"scenes": "nope"}, GOOD)).write_storyboard(brief())
    assert ok == GOOD
    client = Scripted({"scenes": []}, {"title": "x"})
    with pytest.raises(LLMError, match="usable storyboard"):
        LLMWriter(client).write_storyboard(brief())
    assert len(client.calls) == 2


def test_writer_retries_retryable_errors_only():
    assert LLMWriter(Scripted(LLMError("busy", True), GOOD)).write_storyboard(brief()) == GOOD
    client = Scripted(LLMError("bad key", False), GOOD)
    with pytest.raises(LLMError, match="bad key"):
        LLMWriter(client).write_storyboard(brief())
    assert len(client.calls) == 1
    client = Scripted(LLMError("busy", True), LLMError("still busy", True))
    with pytest.raises(LLMError, match="still busy"):
        LLMWriter(client).write_storyboard(brief())


def test_rewrite_prompt_names_the_scene_and_instruction():
    client = Scripted({"caption": "new", "title": "t"})
    LLMWriter(client).rewrite_scene(brief(), [{"caption": "a"}, {"caption": "b"}], 1, "more luxury")
    user = client.calls[0][1]
    assert "ONLY scene 1" in user and "more luxury" in user


def test_get_writer_selection(monkeypatch):
    monkeypatch.delenv("CLIPFORGE_LLM", raising=False)
    assert isinstance(get_writer(), MockWriter)
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    assert get_writer("gemini").name == "gemini"
    with pytest.raises(ValueError, match="unknown LLM"):
        get_writer("nope")


def test_default_text_model_is_flash_lite_and_is_the_one_called(monkeypatch):
    from app.llm.gemini import DEFAULT_MODEL
    assert DEFAULT_MODEL == "gemini-3.5-flash-lite"
    monkeypatch.setenv("GEMINI_API_KEY", "KEY")
    monkeypatch.delenv("CLIPFORGE_LLM_MODEL", raising=False)
    client = GeminiClient.from_env()
    assert client.model == "gemini-3.5-flash-lite"
    urls = []
    client.http_post = lambda url, headers, payload, timeout: (urls.append(url), reply(GOOD))[1]
    client.complete_json("SYS", "USER")
    assert urls == [URL.format(model="gemini-3.5-flash-lite")]


def test_env_var_overrides_the_text_model_and_is_the_one_called(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "KEY")
    monkeypatch.setenv("CLIPFORGE_LLM_MODEL", "my-other-model")
    client = GeminiClient.from_env()
    urls = []
    client.http_post = lambda url, headers, payload, timeout: (urls.append(url), reply(GOOD))[1]
    client.complete_json("SYS", "USER")
    assert client.model == "my-other-model" and urls == [URL.format(model="my-other-model")]


def test_video_provider_model_is_unchanged():
    from app.providers.gemini import DEFAULT_MODEL as VIDEO_MODEL, ENDPOINT
    assert VIDEO_MODEL == "gemini-omni-1.1-flash" and ENDPOINT.endswith("/v1beta/interactions")
