"""The render engine: Timeline -> MP4 with FFmpeg. Costs nothing per video (Standard mode).

Two steps, so that every clip is treated the same whatever it came from:
  1. each clip becomes a *segment*: same size, frame rate and audio format
     (images get zoom/pan, videos get trim/crop; both get the fit mode)
  2. one final pass joins the segments with transitions, burns in text and captions
     (through an ASS subtitle file), overlays the logo and mixes the music.

Needs ffmpeg >= 5 built with libx264, libass and fontconfig (the usual builds).
"""
from __future__ import annotations

import logging
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .media import MediaError, probe
from .timeline import (
    MAX_TOTAL_S, ASPECTS, Clip, Timeline, TimelineError, TextItem, check_transitions,
    estimate_duration,
)

log = logging.getLogger("clipforge.render")

PRESET = "veryfast"
SEGMENT_CRF = 18
OUTPUT_CRF = 20
AUDIO_RATE = 48000
ZOOM = 0.2            # zoom/pan strength: 20% closer over the clip
BLUR = "boxblur=25:2"


class RenderError(Exception):
    """Rendering failed. retryable=False means running it again cannot help."""

    def __init__(self, message: str, retryable: bool = False):
        super().__init__(message)
        self.retryable = retryable


@dataclass(frozen=True)
class RenderResult:
    duration_s: float
    width: int
    height: int
    segments: int


def output_size(aspect_ratio: str, resolution: int) -> tuple[int, int]:
    """Pixel size for an aspect ratio; `resolution` is the short side. Always even numbers."""
    aw, ah = ASPECTS[aspect_ratio]
    if aw >= ah:
        h, w = resolution, round(resolution * aw / ah / 2) * 2
    else:
        w, h = resolution, round(resolution * ah / aw / 2) * 2
    return w, h


# -- running ffmpeg -----------------------------------------------------------
def _run(cmd: list[str], cwd: Path | None, timeout_s: float) -> None:
    full = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y", *cmd]
    try:
        proc = subprocess.run(full, cwd=cwd, capture_output=True, text=True, timeout=timeout_s)
    except subprocess.TimeoutExpired:
        raise RenderError(f"ffmpeg timed out after {timeout_s:.0f}s", retryable=True) from None
    except OSError as exc:
        raise RenderError(f"cannot run ffmpeg: {exc}", retryable=False) from None
    if proc.returncode != 0:
        tail = (proc.stderr or "").strip()[-900:]
        raise RenderError(f"ffmpeg failed: {tail}", retryable=False)


# -- step 1: clip -> segment --------------------------------------------------
def _fit_graph(clip: Clip, w: int, h: int) -> str:
    """Filter graph: [0:v] -> [fit], exactly w x h, using the clip's crop and fit mode."""
    parts, src = [], "0:v"
    if clip.crop:
        c = clip.crop
        parts.append(f"[{src}]crop=iw*{c.w}:ih*{c.h}:iw*{c.x}:ih*{c.y}[cropped]")
        src = "cropped"
    if clip.fit == "cover":
        parts.append(f"[{src}]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h}[fit]")
    elif clip.fit == "contain":
        parts.append(f"[{src}]scale={w}:{h}:force_original_aspect_ratio=decrease,"
                     f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:black[fit]")
    else:  # blur: sharp picture over a blurred, enlarged copy of itself
        parts.append(f"[{src}]split[a][b];"
                     f"[a]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},{BLUR}[bg];"
                     f"[b]scale={w}:{h}:force_original_aspect_ratio=decrease[fg];"
                     f"[bg][fg]overlay=x=(main_w-overlay_w)/2:y=(main_h-overlay_h)/2[fit]")
    return ";".join(parts)


def _motion(motion: str, frames: int) -> tuple[str, str, str]:
    """zoompan expressions (zoom, x, y); `on` is the output frame number."""
    n = max(frames, 1)
    z = 1 + ZOOM
    if motion == "zoom_in":
        return f"1+{ZOOM}*on/{n}", "iw/2-(iw/zoom/2)", "ih/2-(ih/zoom/2)"
    if motion == "zoom_out":
        return f"{z}-{ZOOM}*on/{n}", "iw/2-(iw/zoom/2)", "ih/2-(ih/zoom/2)"
    if motion == "pan_left":
        return f"{z}", f"(iw-iw/zoom)*(1-on/{n})", "(ih-ih/zoom)/2"
    return f"{z}", f"(iw-iw/zoom)*on/{n}", "(ih-ih/zoom)/2"          # pan_right


_SILENCE = ["-f", "lavfi", "-i", f"anullsrc=r={AUDIO_RATE}:cl=stereo"]


def _segment_cmd(clip: Clip, path: Path, out: Path, w: int, h: int, fps: int, dur: float,
                 has_audio: bool) -> list[str]:
    tail_v = f"fps={fps},setsar=1,format=yuv420p[v]"
    if clip.kind == "image":
        frames = max(1, round(dur * fps))
        if clip.motion == "none":
            inputs = ["-loop", "1", "-framerate", str(fps), "-t", f"{dur:.3f}", "-i", str(path)]
            graph = f"{_fit_graph(clip, w, h)};[fit]{tail_v}"
        else:  # fit at double size so the slow zoom has pixels to spare, then zoompan
            z, x, y = _motion(clip.motion, frames)
            inputs = ["-i", str(path)]
            graph = (f"{_fit_graph(clip, w * 2, h * 2)};[fit]zoompan=z='{z}':x='{x}':y='{y}':"
                     f"d={frames}:s={w}x{h}:fps={fps},setsar=1,format=yuv420p[v]")
        inputs += ["-f", "lavfi", "-t", f"{dur:.3f}", "-i", f"anullsrc=r={AUDIO_RATE}:cl=stereo"]
        graph += ";[1:a]anull[a]"
    else:
        inputs = ["-ss", f"{clip.trim_start_s:.3f}", "-t", f"{dur:.3f}", "-i", str(path)]
        graph = f"{_fit_graph(clip, w, h)};[fit]{tail_v}"
        if clip.keep_audio and has_audio:
            graph += (f";[0:a:0]aresample={AUDIO_RATE},aformat=channel_layouts=stereo,"
                      f"volume={clip.volume},apad[a]")
        else:
            inputs += ["-f", "lavfi", "-t", f"{dur:.3f}", "-i", f"anullsrc=r={AUDIO_RATE}:cl=stereo"]
            graph += ";[1:a]anull[a]"
    return [*inputs, "-filter_complex", graph, "-map", "[v]", "-map", "[a]",
            "-t", f"{dur:.3f}", "-r", str(fps),
            "-c:v", "libx264", "-preset", PRESET, "-crf", str(SEGMENT_CRF), "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", "-ar", str(AUDIO_RATE), "-ac", "2", str(out)]


# -- text and captions (ASS subtitle file) ------------------------------------
def _ass_time(t: float) -> str:
    cs = int(round(t * 100))
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def _ass_color(hex_rgb: str, alpha: int = 0) -> str:
    r, g, b = hex_rgb[1:3], hex_rgb[3:5], hex_rgb[5:7]
    return f"&H{alpha:02X}{b}{g}{r}"


def _ass_text(text: str) -> str:
    text = text.replace("\\", "/").replace("{", "(").replace("}", ")")
    return text.replace("\r", "").replace("\n", "\\N")


def build_ass(tl: Timeline, w: int, h: int, total: float) -> str | None:
    items: list[TextItem] = [t for t in (*tl.texts, *tl.captions) if t.start_s < total]
    if not items:
        return None
    align = {"top": 8, "center": 5, "bottom": 2}
    styles: dict[tuple, str] = {}
    lines = []
    for it in items:
        key = (it.position, it.size_pct, it.color, it.box, it.caption)
        if key not in styles:
            size = round(it.size_pct / 100 * h)
            margin_v = round(0.08 * h) if it.position != "center" else 0
            if it.box:   # opaque semi-transparent box behind the text (libass: OutlineColour)
                border, outline, back = 3, round(size * 0.3), _ass_color("#000000", 0x66)
                outline_colour = back
            else:        # thin dark outline keeps text readable on any picture
                border, outline = 1, max(2, round(size * 0.07))
                outline_colour, back = _ass_color("#000000"), _ass_color("#000000", 0x80)
            styles[key] = (
                f"Style: S{len(styles)},{tl.font},{size},{_ass_color(it.color)},&H00FFFFFF,"
                f"{outline_colour},{back},-1,0,0,0,100,100,0,0,{border},{outline},0,"
                f"{align[it.position]},{round(0.06 * w)},{round(0.06 * w)},{margin_v},1")
        end = min(it.end_s, total)
        fade = "{\\fad(200,200)}" if end - it.start_s >= 0.8 else ""
        name = styles[key].split(",")[0].split(": ")[1]
        lines.append(f"Dialogue: 0,{_ass_time(it.start_s)},{_ass_time(end)},{name},,0,0,0,,"
                     f"{fade}{_ass_text(it.text)}")
    header = (
        "[Script Info]\nScriptType: v4.00+\n"
        f"PlayResX: {w}\nPlayResY: {h}\nWrapStyle: 0\nScaledBorderAndShadow: yes\n\n"
        "[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
        "OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, "
        "Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, "
        "Encoding\n")
    events = ("\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, "
              "Effect, Text\n")
    return header + "\n".join(styles.values()) + "\n" + events + "\n".join(lines) + "\n"


# -- step 2: join + overlays + music ------------------------------------------
def _join_graph(tl: Timeline, durations: list[float], total_inputs: int, has_subs: bool,
                logo_idx: int | None, music_idx: int | None, w: int) -> tuple[str, float]:
    clips, n = tl.clips, len(tl.clips)
    parts, v, a, acc = [], "0:v", "0:a", durations[0]
    for i in range(1, n):
        tr = clips[i].transition
        nv, na = f"vj{i}", f"aj{i}"
        if tr.name == "cut":
            parts.append(f"[{v}][{i}:v]concat=n=2:v=1:a=0[{nv}]")
            parts.append(f"[{a}][{i}:a]concat=n=2:v=0:a=1[{na}]")
            acc += durations[i]
        else:
            parts.append(f"[{v}][{i}:v]xfade=transition={tr.name}:duration={tr.duration_s}:"
                         f"offset={acc - tr.duration_s:.3f}[{nv}]")
            parts.append(f"[{a}][{i}:a]acrossfade=d={tr.duration_s}[{na}]")
            acc += durations[i] - tr.duration_s
        v, a = nv, na
    total = acc

    parts.append(f"[{v}]null[vbase]")
    v = "vbase"
    if has_subs:
        parts.append(f"[{v}]ass=subs.ass[vsub]")
        v = "vsub"
    if logo_idx is not None:
        lg = tl.logo
        m = f"{lg.margin_pct / 100 * w:.0f}"
        pos = {"top_left": (m, m), "top_right": (f"W-w-{m}", m),
               "bottom_left": (m, f"H-h-{m}"), "bottom_right": (f"W-w-{m}", f"H-h-{m}")}[lg.position]
        parts.append(f"[{logo_idx}:v]scale={round(lg.width_pct / 100 * w / 2) * 2}:-1,format=rgba,"
                     f"colorchannelmixer=aa={lg.opacity}[logo]")
        parts.append(f"[{v}][logo]overlay={pos[0]}:{pos[1]}[vlogo]")
        v = "vlogo"
    if music_idx is not None:
        mu = tl.music
        fade_out = min(mu.fade_out_s, total)
        chain = (f"[{music_idx}:a]aresample={AUDIO_RATE},aformat=channel_layouts=stereo,"
                 f"volume={mu.volume}")
        if mu.fade_in_s:
            chain += f",afade=t=in:d={mu.fade_in_s}"
        if fade_out:
            chain += f",afade=t=out:st={max(total - fade_out, 0):.3f}:d={fade_out}"
        parts.append(chain + "[music]")
        parts.append(f"[{a}][music]amix=inputs=2:duration=first:normalize=0:dropout_transition=0[amix]")
        a = "amix"
    parts.append(f"[{v}]null[vout]")
    parts.append(f"[{a}]anull[aout]")
    return ";".join(parts), total


# -- public entry point -------------------------------------------------------
def render_timeline(tl: Timeline, resolve: Callable[[str], Path], out_path: Path, *,
                    max_total_s: float = MAX_TOTAL_S, timeout_s: float = 1800,
                    workdir: Path | None = None) -> RenderResult:
    """Render `tl` to `out_path`. `resolve` maps a storage key to a real file path."""
    w, h = output_size(tl.aspect_ratio, tl.resolution)
    own_tmp = workdir is None
    work = Path(workdir or tempfile.mkdtemp(prefix="clipforge-render-"))
    try:
        # 1. find and probe every source
        def source(key: str, what: str) -> Path:
            try:
                p = Path(resolve(key))
            except ValueError as exc:
                raise RenderError(f"{what}: invalid path {key!r}") from None
            if not p.is_file():
                raise RenderError(f"{what}: file not found in storage: {key!r}")
            return p

        paths, infos, durations = [], [], []
        for i, clip in enumerate(tl.clips):
            p = source(clip.src, f"clips[{i}]")
            try:
                info = probe(p)
            except MediaError as exc:
                raise RenderError(f"clips[{i}]: {exc}") from None
            if not info.has_video or not info.width or not info.height:
                # ffprobe happily "reads" garbage as a 0x0 picture, so check the size too
                raise RenderError(f"clips[{i}]: cannot read media: {clip.src!r} is not a valid "
                                  "image or video")
            if clip.kind == "image":
                dur = clip.duration_s
            else:
                avail = (info.duration or 0) - clip.trim_start_s
                if avail <= 0.1:
                    raise RenderError(f"clips[{i}]: trim_start_s is past the end of the video")
                dur = clip.duration_s if clip.duration_s is not None else avail
                if dur > avail + 0.05:
                    raise RenderError(f"clips[{i}]: asks for {dur:.1f}s but only {avail:.1f}s "
                                      "remain after trim_start_s")
            paths.append(p)
            infos.append(info)
            durations.append(dur)
        try:
            check_transitions(tl.clips, durations)
        except TimelineError as exc:
            raise RenderError(str(exc)) from None
        est = estimate_duration(tl.clips, durations)
        if est > max_total_s + 1e-6:
            raise RenderError(f"the video would be {est:.0f}s long; the limit is {max_total_s:.0f}s")
        logo_path = source(tl.logo.src, "logo") if tl.logo else None
        music_path = source(tl.music.src, "music") if tl.music else None
        for what, extra, need_audio in (("logo", logo_path, False), ("music", music_path, True)):
            if extra is None:
                continue
            try:
                ex = probe(extra)
            except MediaError as exc:
                raise RenderError(f"{what}: {exc}") from None
            if (need_audio and not ex.has_audio) or (not need_audio and not (ex.width and ex.height)):
                raise RenderError(f"{what}: cannot read media: not a valid "
                                  f"{'audio file' if need_audio else 'image'}")

        # 2. clips -> uniform segments
        seg_paths, seg_durs = [], []
        for i, clip in enumerate(tl.clips):
            seg = work / f"seg_{i:03d}.mp4"
            _run(_segment_cmd(clip, paths[i], seg, w, h, tl.fps, durations[i], infos[i].has_audio),
                 None, timeout_s)
            try:
                actual = probe(seg).duration or durations[i]
            except MediaError as exc:
                raise RenderError(str(exc)) from None
            seg_paths.append(seg)
            seg_durs.append(actual)

        # 3. join, overlay, mix, encode
        inputs = [arg for seg in seg_paths for arg in ("-i", str(seg))]
        logo_idx = music_idx = None
        if logo_path:
            logo_idx = len(seg_paths)
            inputs += ["-loop", "1", "-i", str(logo_path)]
        if music_path:
            music_idx = len(seg_paths) + (1 if logo_path else 0)
            inputs += (["-stream_loop", "-1"] if tl.music.loop else []) + ["-i", str(music_path)]
        # total is needed for the subtitle file, so compute it with a dry run of the join maths
        _, total = _join_graph(tl, seg_durs, len(inputs), False, None, None, w)
        ass = build_ass(tl, w, h, total)
        if ass:
            (work / "subs.ass").write_text(ass, encoding="utf-8")
        graph, total = _join_graph(tl, seg_durs, len(inputs), ass is not None, logo_idx,
                                   music_idx, w)
        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        _run([*inputs, "-filter_complex", graph, "-map", "[vout]", "-map", "[aout]",
              "-t", f"{total:.3f}", "-r", str(tl.fps),
              "-c:v", "libx264", "-preset", PRESET, "-crf", str(OUTPUT_CRF), "-pix_fmt", "yuv420p",
              "-c:a", "aac", "-b:a", "192k", "-ar", str(AUDIO_RATE), "-ac", "2",
              "-movflags", "+faststart", str(out_path.resolve())], work, timeout_s)
        return RenderResult(duration_s=total, width=w, height=h, segments=len(seg_paths))
    finally:
        if own_tmp:
            shutil.rmtree(work, ignore_errors=True)
