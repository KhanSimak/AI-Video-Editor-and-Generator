"""Command-to-edit service: 'make the intro shorter' -> checked operations -> new timeline.

Stateless: the editor sends the current timeline and the sentence; the answer is the proposed new
timeline plus a plain list of what changed. The editor decides whether to keep it (and can undo).
"""
from __future__ import annotations

from .db import Database
from .edit_ops import EditError, apply_operations, effective_total
from .llm import LLMError, Writer
from .llm.base import EditContext
from .storyboards import ServiceError
from .timeline import TimelineError, parse_timeline

MAX_COMMAND = 500


class EditService:
    def __init__(self, db: Database, writer: Writer):
        self.db, self.writer = db, writer

    # -- context ------------------------------------------------------------
    def _asset(self, src: str) -> dict:
        return self.db.get_asset_by_key(src) or {}

    def context(self, doc: dict) -> EditContext:
        def full_len(src):
            return self._asset(src).get("duration_s")
        lengths, available, lines = [], [], []
        end = 0.0
        for i, c in enumerate(doc["clips"]):
            avail = None
            if c["type"] == "video":
                full = full_len(c["src"])
                avail = max(0.5, full - (c.get("trim_start_s") or 0)) if full else None
            length = c.get("duration_s") if c.get("duration_s") is not None else (avail if c["type"] == "video" else 4.0)
            lengths.append(length)
            available.append(avail)
            name = (self._asset(c["src"]).get("meta") or {}).get("name") or c["src"]
            bits = [f'{i + 1}. {c["type"]} "{name}"', f"plays {length:g}s" if length is not None else "length unknown"]
            if c["type"] == "image":
                bits.append(f'motion {c.get("motion", "none")}')
            else:
                bits.append("sound " + ("off" if c.get("keep_audio") is False else "on"))
                if c.get("trim_start_s"):
                    bits.append(f'starts {c["trim_start_s"]:g}s in')
            bits.append(f'fit {c.get("fit", "cover")}')
            if i and c.get("transition_in"):
                t = c["transition_in"]
                bits.append(f'transition {t["type"]} {t["duration_s"]:g}s')
            lines.append("  " + ", ".join(bits))
        total = effective_total(doc, full_len)
        texts = [f'  {k} {i + 1}: "{t["text"]}" {t["start_s"]:g}s-{t["end_s"]:g}s, {t.get("position", "")}'
                 for k, key in (("title", "texts"), ("caption", "captions")) for i, t in enumerate(doc.get(key, []))]
        music = doc.get("music")
        logo = doc.get("logo")
        summary = "\n".join([
            f'Format {doc.get("aspect_ratio", "9:16")}, {doc.get("resolution", 720)}p, {doc.get("fps", 30)} fps; total '
            + (f"{total:g}s" if total else "length unknown"),
            "Clips:", *lines, "Titles and captions:" if texts else "No titles or captions.", *texts,
            f'Music: volume {music.get("volume", 0.25):g}' if music else "No music.",
            f'Logo: {logo.get("position", "top_right")}' if logo else "No logo."])
        return EditContext(doc, lengths, available, total, summary)

    # -- the use-case ---------------------------------------------------------
    def propose(self, body: dict) -> dict:
        command = str(body.get("command") or "").strip()
        if not command:
            raise ServiceError("type what you want to change, for example: make the intro shorter")
        if len(command) > MAX_COMMAND:
            raise ServiceError(f"the command is too long ({MAX_COMMAND} characters at most)")
        doc = body.get("timeline")
        try:
            parse_timeline(doc)
        except TimelineError as exc:
            raise ServiceError(f"fix the timeline first: {exc}") from None
        ctx = self.context(doc)
        error, last_error = "", ""
        for attempt in range(2):                                      # one retry, telling the model what was wrong
            try:
                plan = self.writer.plan_edit(command, ctx, error)
            except LLMError as exc:
                raise ServiceError(f"the AI assistant failed: {exc}", 502 if exc.retryable else 422) from None
            ops = plan["operations"]
            if not ops:                                               # nothing to do, or it cannot be done
                return {"reply": plan["reply"] or "I could not find anything to change.", "operations": [],
                        "changes": [], "timeline": doc, "changed": False}
            try:
                new, changes = apply_operations(doc, ops, ctx.total_s)
            except EditError as exc:
                error = last_error = str(exc)
                if not getattr(self.writer, "learns_from_errors", False):   # the rule-based planner cannot improve on retry
                    break
                continue
            return {"reply": plan["reply"], "operations": ops, "changes": changes, "timeline": new,
                    "changed": new != doc}
        raise ServiceError(f"I could not apply that: {last_error}")
