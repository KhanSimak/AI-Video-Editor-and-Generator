"""Free, offline command planner: understands common editing sentences with plain rules.

It is deliberately limited (an LLM understands far more), but it is deterministic, costs nothing,
and makes the whole 'type a command' feature demoable without any API key.
"""
from __future__ import annotations

import re

from .base import EditContext

ORD = {"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6, "seventh": 7, "eighth": 8,
       "ninth": 9, "tenth": 10}
NOUN = r"(?:clip|scene|photo|picture|shot|image|slide)s?"
VERBS = "add|remove|delete|make|set|use|change|move|swap|turn|lower|raise|mute|duplicate|drop|put|apply|zoom|pan|show|keep|give"
TRANSITIONS = [(r"cross\s*-?dissolve|dissolve", "dissolve"), (r"fade", "fade"), (r"wipe\s*right", "wiperight"), (r"wipe", "wipeleft"),
               (r"slide\s*right", "slideright"), (r"slide", "slideleft"), (r"circle|iris", "circleopen")]
CAPABILITIES = ("I can change clip lengths, order, motion (zoom/pan), fit, transitions, titles and captions, "
                "music volume, the logo, and the video format (vertical, square, landscape, quality).")


def _secs(text: str):
    m = re.search(r"(\d+(?:\.\d+)?)\s*(?:s\b|sec\b|secs\b|seconds?\b)", text)
    return float(m.group(1)) if m else None


def _ref(text: str, n: int):
    """Which clip does the sentence talk about? -> 1-based int, 'all', or None."""
    if re.search(r"\b(?:all|every|each|everything|whole|entire)\b", text):
        return "all"
    m = re.search(rf"\b{NOUN}\s*#?\s*(\d+)\b", text) or re.search(rf"\b(?:no\.?|number)\s*(\d+)\b", text)
    if m:
        return int(m.group(1))
    m = re.search(rf"\b(first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|last|final)\s+{NOUN}", text)
    if m:
        return n if m.group(1) in ("last", "final") else ORD[m.group(1)]
    if re.search(r"\b(?:intro|opening|beginning|start)\b", text):
        return 1
    if re.search(r"\b(?:outro|ending|closing|end)\b", text):
        return n
    return None


def _quoted(text: str):
    m = re.search(r"[\"“”](.+?)[\"“”]", text) or re.search(r"(?<!\w)['‘](.+?)['’](?!\w)", text)
    return m.group(1).strip() if m else None


def _split(command: str) -> list[str]:
    """Split 'a and then b' into separate commands without breaking quoted text."""
    quotes: list[str] = []

    def hide(m):
        quotes.append(m.group(0))
        return f"\x00{len(quotes) - 1}\x00"
    hidden = re.sub(r"[\"“”].+?[\"“”]|(?<!\w)['‘].+?['’](?!\w)", hide, command)
    parts = re.split(rf"\s*(?:;|\bthen\b|\.\s+|\band\s+(?=(?:{VERBS})\b))\s*", hidden.strip(), flags=re.I)
    return [re.sub(r"\x00(\d+)\x00", lambda m: quotes[int(m.group(1))], p).strip(" .,!") for p in parts if p.strip(" .,!")]


class Planner:
    def __init__(self, ctx: EditContext):
        self.ctx, self.n = ctx, len(ctx.timeline["clips"])
        self.ops: list[dict] = []
        self.said: list[str] = []
        self.unclear: list[str] = []

    # -- one sentence -----------------------------------------------------
    def sentence(self, raw: str) -> None:
        s = raw.lower()
        for rule in (self.add_text, self.remove_things, self.music, self.swap, self.move, self.remove_clip, self.duplicate,
                     self.transitions, self.motion, self.fit, self.project, self.duration):
            if rule(s, raw):
                return
        self.unclear.append(raw)

    def add_text(self, s, raw):
        m = re.search(r"\badd\s+(?:a\s+|an\s+|some\s+)?(title|heading|caption|subtitle|text)\b", s)
        if not m:
            return False
        kind = "caption" if m.group(1) in ("caption", "subtitle") else "title"
        text = _quoted(raw)
        if not text:
            m2 = re.search(r"\b(?:saying|that says|which says|reading|says|with the text|:)\s*(.+)$", raw, re.I) or \
                re.search(rf"\b{m.group(1)}\s+(?!at\b)(.+)$", raw, re.I)
            text = re.sub(r"\s+(?:at|to)\s+the\s+(?:start|beginning|end|top|bottom|middle|center|centre)(?:\s+of\s+the\s+video)?\s*$", "",
                          m2.group(1).strip(), flags=re.I).strip(" \"'") if m2 else ""
        if not text:
            self.said.append(f"What should the {kind} say? For example: add a {kind} \"Summer Sale\".")
            return True
        op = {"op": "add_text", "kind": kind, "text": text, "at": "end" if re.search(r"\b(?:at\s+the\s+end|ending|end of)\b", s) else "start"}
        for word, pos in (("top", "top"), ("bottom", "bottom"), ("middle", "center"), ("center", "center"), ("centre", "center")):
            if re.search(rf"\b(?:at\s+the\s+|in\s+the\s+|on\s+the\s+)?{word}\b", s.replace(text.lower(), "")):
                op["position"] = pos
                break
        self.ops.append(op)
        return True

    def remove_things(self, s, raw):
        m = re.search(r"\b(?:remove|delete|drop|get rid of|clear|no)\s+(?:all\s+)?(?:the\s+)?(titles?|headings?|captions?|subtitles?|text|music|soundtrack|logo|watermark)\b", s)
        if not m:
            return False
        what = m.group(1)
        if what.startswith(("music", "soundtrack")):
            self.ops.append({"op": "remove_music"})
        elif what in ("logo", "watermark"):
            self.ops.append({"op": "remove_logo"})
        else:
            kinds = ["caption"] if what.startswith(("caption", "subtitle")) else ["title"] if what.startswith(("title", "heading")) else ["title", "caption"]
            self.ops += [{"op": "remove_text", "kind": k, "index": "all"} for k in kinds]
        return True

    def music(self, s, raw):
        if "music" not in s and "soundtrack" not in s:
            return False
        cur = (self.ctx.timeline.get("music") or {}).get("volume", 0.25)
        if re.search(r"\bmute\b|\bsilent\b", s):
            vol = 0
        elif re.search(r"\b(lower|reduce|quieter|softer|turn down|decrease|less)\b", s):
            vol = round(cur * 0.5, 2)
        elif re.search(r"\b(louder|raise|increase|turn up|boost|more)\b", s):
            vol = round(min(2.0, cur * 1.5), 2)
        else:
            return False
        self.ops.append({"op": "set_music", "fields": {"volume": vol}})
        return True

    def swap(self, s, raw):
        m = re.search(rf"\bswap\s+(?:{NOUN}\s*)?(\d+)\s*(?:and|with|&)\s*(?:{NOUN}\s*)?(\d+)", s)
        if not m:
            return False
        self.ops.append({"op": "swap_clips", "a": int(m.group(1)), "b": int(m.group(2))})
        return True

    def move(self, s, raw):
        if not re.search(r"\bmove\b", s):
            return False
        ref = _ref(re.split(r"\bto\b", s)[0], self.n)
        m = re.search(r"\bto\s+(?:the\s+)?(start|beginning|front|end|back|last|(?:position\s*)?(\d+))", s)
        if not isinstance(ref, int) or not m:
            return False
        dest = 1 if m.group(1) in ("start", "beginning", "front") else self.n if m.group(1) in ("end", "back", "last") else int(m.group(2))
        self.ops.append({"op": "move_clip", "clip": ref, "to": dest})
        return True

    def remove_clip(self, s, raw):
        m = re.search(rf"\b(?:remove|delete|drop|cut)\s+(?:the\s+)?(.+)$", s)
        if not m or not re.search(NOUN + r"|\bintro\b|\boutro\b|\bending\b", m.group(1)):
            return False
        ref = _ref(m.group(1), self.n)
        if not isinstance(ref, int):
            return False
        self.ops.append({"op": "remove_clip", "clip": ref})
        return True

    def duplicate(self, s, raw):
        m = re.search(r"\b(?:duplicate|copy|repeat)\s+(.+)$", s)
        ref = _ref(m.group(1), self.n) if m else None
        if not isinstance(ref, int):
            return False
        self.ops.append({"op": "duplicate_clip", "clip": ref})
        return True

    def transitions(self, s, raw):
        if re.search(r"\b(?:no|remove|without|hard)\s+(?:the\s+)?(?:transitions?|cuts?)\b|\bcut(?:s)? only\b", s):
            self.ops.append({"op": "set_transition", "clip": "all", "type": "cut"})
            return True
        if "transition" not in s and not re.search(rf"\b(?:use|add|apply|set|change|make|with)\b.*\b(?:fade|dissolve|wipe|slide|circle)", s):
            return False
        for pattern, name in TRANSITIONS:
            if re.search(pattern, s):
                op = {"op": "set_transition", "clip": "all", "type": name}
                ref = _ref(s, self.n)
                if isinstance(ref, int):
                    op["clip"] = ref
                if (d := _secs(s)) is not None:
                    op["duration_s"] = d
                self.ops.append(op)
                return True
        return False

    def motion(self, s, raw):
        table = [(r"\bno\s+motion\b|\bstatic\b|\bstill\b|\bstop\s+moving\b|\bremove\s+(?:the\s+)?motion\b", "none"),
                 (r"zoom\s*out", "zoom_out"), (r"zoom|ken\s*burns", "zoom_in"), (r"pan\s*left", "pan_left"), (r"pan\s*right|\bpan\b", "pan_right")]
        for pattern, value in table:
            if re.search(pattern, s):
                ref = _ref(s, self.n)
                self.ops.append({"op": "set_clip", "clip": ref if isinstance(ref, int) else "all", "fields": {"motion": value}})
                return True
        return False

    def fit(self, s, raw):
        table = [(r"(?:show|keep|fit)\s+(?:the\s+)?(?:whole|full|entire)|no\s+crop|don'?t\s+crop|without\s+crop|black\s+bars", "contain"),
                 (r"blur(?:red)?\s+(?:the\s+)?(?:background|bars|edges)|blurred", "blur"),
                 (r"fill\s+the\s+(?:frame|screen)|crop\s+to\s+fill|full\s*screen", "cover")]
        for pattern, value in table:
            if re.search(pattern, s):
                ref = _ref(s, self.n)
                self.ops.append({"op": "set_clip", "clip": ref if isinstance(ref, int) else "all", "fields": {"fit": value}})
                return True
        return False

    def project(self, s, raw):
        fields = {}
        if re.search(r"\b(?:vertical|portrait|9:16|9x16|reels?|tiktok|shorts|stories|story)\b", s):
            fields["aspect_ratio"] = "9:16"
        elif re.search(r"\b(?:square|1:1)\b", s):
            fields["aspect_ratio"] = "1:1"
        elif re.search(r"\b4:5\b", s):
            fields["aspect_ratio"] = "4:5"
        elif re.search(r"\b(?:landscape|horizontal|widescreen|16:9|youtube)\b", s):
            fields["aspect_ratio"] = "16:9"
        if m := re.search(r"\b(1080|720|480)p?\b|\b(full\s*hd)\b", s):
            fields["resolution"] = 1080 if m.group(2) else int(m.group(1))
        if m := re.search(r"\b(24|25|30|60)\s*fps\b", s):
            fields["fps"] = int(m.group(1))
        if not fields:
            return False
        self.ops.append({"op": "set_project", "fields": fields})
        return True

    def duration(self, s, raw):
        shorter = re.search(r"\b(shorter|shorten|trim|cut down|reduce|quicker|faster|speed up|less)\b", s)
        longer = re.search(r"\b(longer|lengthen|extend|stretch|slower|more time|add time)\b", s)
        secs, pct = _secs(s), re.search(r"(\d+(?:\.\d+)?)\s*%", s)
        absolute = secs is not None and not re.search(r"\bby\b", s) and not (shorter or longer) or \
            (secs is not None and re.search(r"\b(?:to|be|last|lasts|each|per|for)\b", s) and not re.search(r"\bby\b", s))
        if not (shorter or longer or absolute):
            return False
        ref = _ref(s, self.n)
        targets = list(range(1, self.n + 1)) if ref in (None, "all") else [ref]
        for i in targets:
            if not 1 <= i <= self.n:
                self.ops.append({"op": "set_clip", "clip": i, "fields": {"duration_s": 1}})   # apply() reports "no clip i"
                continue
            cur = self.ctx.lengths[i - 1]
            if absolute:
                new = secs
            elif cur is None:
                continue
            elif secs is not None:
                new = cur - secs if shorter else cur + secs
            elif pct:
                new = cur * (1 - float(pct.group(1)) / 100) if shorter else cur * (1 + float(pct.group(1)) / 100)
            else:
                new = cur * (0.7 if shorter else 1.4)
            avail = self.ctx.available[i - 1]
            new = round(max(0.5, min(new, avail if avail else 60.0, 60.0)) * 2) / 2 if not absolute else max(0.5, min(new, avail or 60.0))
            if cur is None or abs(new - cur) > 1e-9:
                self.ops.append({"op": "set_clip", "clip": i, "fields": {"duration_s": round(new, 2)}})
        return True


def plan(command: str, ctx: EditContext) -> dict:
    p = Planner(ctx)
    for part in _split(command):
        p.sentence(part)
    reply = " ".join(p.said)
    if p.unclear:
        reply = (reply + " " if reply else "") + "I didn't understand: " + "; ".join(f"“{u}”" for u in p.unclear) + ". " + CAPABILITIES
    if p.ops and not p.unclear and not reply:
        reply = "Done."
    elif p.ops and p.unclear:
        reply = "I made some of the changes. " + reply
    return {"reply": reply, "operations": p.ops}
