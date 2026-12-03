"""The four industry presets. A preset is just *data*: how the story is structured, what tone the
LLM should use, and how the finished timeline should look (pace, motion, transitions, captions).
The same engine serves all four; adding an industry means adding one entry here."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Preset:
    key: str
    label: str
    blurb: str                       # one line for the UI
    aspect_ratio: str
    scene_s: float                   # typical seconds per scene
    tone: str                        # guidance for the LLM
    beats: tuple[tuple[str, str], ...]   # story structure: (caption, visual idea); last one is the call to action
    motions: tuple[str, ...]         # image motion, cycled scene by scene
    fit: str
    transition: str
    transition_s: float
    caption_position: str = "bottom"
    caption_size_pct: float = 4.4


PRESETS: dict[str, Preset] = {p.key: p for p in (
    Preset(
        key="real_estate", label="Real estate", aspect_ratio="16:9", scene_s=5.0,
        blurb="Turn listing photos into a premium property tour.",
        tone="warm, aspirational and elegant; sell the lifestyle, not the square footage; no exaggerated claims",
        beats=(("Welcome home", "exterior at golden hour, slow push-in toward the entrance"),
               ("Light-filled living space", "wide living room, soft daylight, slow pan across the room"),
               ("A kitchen made for hosting", "kitchen details, clean counters, gentle slide"),
               ("Rest and recharge", "bedroom, calm tones, slow zoom"),
               ("Space to unwind outdoors", "garden or balcony, slow pull-back reveal"),
               ("Book your private viewing", "return to the exterior, hold on the final frame")),
        motions=("zoom_in", "pan_right", "zoom_out", "pan_left"), fit="cover",
        transition="dissolve", transition_s=0.8),
    Preset(
        key="ecommerce", label="E-commerce", aspect_ratio="4:5", scene_s=3.5,
        blurb="Product ad that highlights features and drives the click.",
        tone="confident, benefit-led and concrete; short punchy lines; one clear claim per scene",
        beats=(("Meet your new favourite", "product hero shot on a clean background, slow rotation"),
               ("Made to last", "close-up of material and craftsmanship"),
               ("Designed for you", "product in everyday use, lifestyle setting"),
               ("Loved by customers", "happy-customer feeling, bright and warm"),
               ("Shop now", "product with a clear call to action")),
        motions=("zoom_in", "pan_left", "zoom_in", "pan_right"), fit="cover",
        transition="slideleft", transition_s=0.4),
    Preset(
        key="social", label="Social media", aspect_ratio="9:16", scene_s=2.5,
        blurb="Fast vertical short for Reels, Shorts and TikTok.",
        tone="energetic, casual and scroll-stopping; hook in the first two seconds; very short captions",
        beats=(("Wait for it", "bold hook, strong motion from the first frame"),
               ("Here's the secret", "quick reveal, tight framing"),
               ("It gets better", "fast close-ups, high energy"),
               ("You need this", "payoff shot"),
               ("Follow for more", "end card with a clear call to follow")),
        motions=("zoom_in", "zoom_out", "pan_left", "zoom_in"), fit="cover",
        transition="wipeleft", transition_s=0.25, caption_position="center", caption_size_pct=6.5),
    Preset(
        key="marketing", label="Marketing", aspect_ratio="16:9", scene_s=5.0,
        blurb="Brand or product explainer: problem, solution, proof, call to action.",
        tone="professional, clear and persuasive; problem first, then the solution, then proof",
        beats=(("The problem", "relatable frustration, muted colours"),
               ("There is a better way", "turning point, brighter light"),
               ("How it works", "product or process in clean detail"),
               ("Proof it works", "results, confidence, success"),
               ("Get started today", "brand close with a clear call to action")),
        motions=("pan_right", "zoom_in", "pan_left", "zoom_out"), fit="cover",
        transition="fade", transition_s=0.6),
)}


def get_preset(key: str) -> Preset:
    try:
        return PRESETS[key]
    except KeyError:
        raise ValueError(f"unknown preset {key!r}; choose one of {sorted(PRESETS)}") from None
