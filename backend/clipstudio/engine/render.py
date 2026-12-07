"""Rendering the final clips: the 9:16 clip, the 4:5 X headline version, encoders and cuts."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Callable, Optional

from .. import finishing, motion, reframe, styles
from .layout import RenderOptions, _clamp, _even, _follows, _out_segments, camera_commands, plan_shots, seg_chain
from .overlays import hook_emoji_spec, image_chain, image_specs, logo_spec, progress_chain, with_watermark
from .proc import Cancelled, OUT_H, OUT_W, _run, has_audio, probe_duration, probe_fps
from .upscale import upscale_video


_NVENC: Optional[bool] = None
JOIN_FADE = 0.015   # s of audio fade out + in at each cut (30 ms in all)


def nvenc_available() -> bool:
    global _NVENC
    if _NVENC is None:
        try:
            r = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                                "color=s=256x256:d=0.2", "-c:v", "h264_nvenc", "-f", "null", "-"],
                               capture_output=True, timeout=20)
            _NVENC = r.returncode == 0
        except (OSError, subprocess.SubprocessError):
            _NVENC = False
    return _NVENC


def video_encoder(opts: RenderOptions, allow_gpu: bool = True) -> list[str]:
    """One high-quality encode: NVENC on an NVIDIA GPU (fast), else x264 at CRF 18."""
    if allow_gpu and opts.encoder in ("auto", "nvenc") and nvenc_available():
        return ["-c:v", "h264_nvenc", "-preset", "p6", "-tune", "hq", "-rc", "vbr", "-cq", "19", "-b:v", "0",
                "-maxrate", "30M", "-bufsize", "60M", "-profile:v", "high"]
    return ["-c:v", "libx264", "-preset", opts.preset, "-crf", "18"]


def blank_analysis(path) -> dict:
    """Framing info for a video nobody analysed: its size, no bars, nothing tracked."""
    w, h = reframe.probe_size(path)
    return {"v": reframe.VERSION, "a": 0.0, "b": 0.0, "W": w, "H": h, "fps": reframe.SAMPLE_FPS, "n": 0,
            "bars": {"x": 0.0, "y": 0.0, "w": 1.0, "h": 1.0}, "cuts": [], "tracks": [], "motion": [],
            "cam": None, "cam_kind": "none"}


def _filter_path(p: Path, cwd: Path) -> str:
    """A path ffmpeg's filter parser accepts: relative if possible (no drive colon), else escaped."""
    try:
        rel = os.path.relpath(p, cwd)
        return rel.replace("\\", "/")
    except ValueError:  # different drive on Windows
        return str(p).replace("\\", "/").replace(":", "\\:")


def thumbnail(video: Path, out: Path, at: float = 1.0, width: int = 360) -> Path:
    """One JPEG frame of a rendered clip (for the clip grid)."""
    at = max(0.0, min(at, probe_duration(video) / 2)) if video.exists() else at
    _run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{at:.2f}", "-i", str(video),
          "-frames:v", "1", "-vf", f"scale={width}:-2", "-q:v", "4", str(out)])
    return out


def apply_cuts(cut: Path, keeps: list[tuple[float, float]], out: Path, cancel: Callable[[], bool],
               joins: Optional[list[dict]] = None) -> None:
    """Keep only `keeps` (seconds from the start of `cut`) and join them: the clean-up cuts and
    the parts deleted by hand. `joins` (transitions.plan, one per join) gives each join its
    transition: the pieces on both sides borrow half of it from the cut part, so the clip keeps
    its length. A plain cut gets a few ms of audio fade on each side, so it doesn't click."""
    from .. import transitions
    audio = has_audio(cut)
    n = len(keeps)
    joins = joins or [{"tr": "cut", "d": 0.0}] * (n - 1)
    smooth = any(j["tr"] != "cut" for j in joins)
    fps = (probe_fps(cut) or 30.0) if smooth else 0
    # each piece, widened into the cut parts for the transitions next to it
    ext = []
    for i, (a, b) in enumerate(keeps):
        lead = joins[i - 1]["d"] / 2 if i > 0 and joins[i - 1]["tr"] != "cut" else 0.0
        tail = joins[i]["d"] / 2 if i < n - 1 and joins[i]["tr"] != "cut" else 0.0
        ext.append((a - lead, b + tail))
    parts = []
    norm = f",fps={fps:.4f},settb=AVTB,format=yuv420p" if smooth else ""
    for i, (a, b) in enumerate(ext):
        parts.append(f"[0:v]trim=start={max(0.0, a):.3f}:end={b:.3f},setpts=PTS-STARTPTS{norm}[v{i}]")
        if audio:
            fades = ""
            if i > 0 and joins[i - 1]["tr"] == "cut":  # no click where hard-cut pieces meet
                fades += f",afade=t=in:st=0:d={min(JOIN_FADE, (b - a) / 3):.3f}"
            if i < n - 1 and joins[i]["tr"] == "cut":
                f = min(JOIN_FADE, (b - a) / 3)
                fades += f",afade=t=out:st={b - a - f:.3f}:d={f:.3f}"
            parts.append(f"[0:a]atrim=start={max(0.0, a):.3f}:end={b:.3f},asetpts=PTS-STARTPTS{fades}[a{i}]")
    if not smooth:
        labels = "".join(f"[v{i}]" + (f"[a{i}]" if audio else "") for i in range(n))
        parts.append(f"{labels}concat=n={n}:v=1:a={1 if audio else 0}[v]" + ("[a]" if audio else ""))
    else:
        v, a_, length = "v0", "a0", ext[0][1] - max(0.0, ext[0][0])
        for i in range(1, n):
            j = joins[i - 1]
            seg = ext[i][1] - max(0.0, ext[i][0])
            if j["tr"] == "cut":
                parts.append(f"[{v}][v{i}]concat=n=2:v=1:a=0[x{i}]")
                if audio:
                    parts.append(f"[{a_}][a{i}]concat=n=2:v=0:a=1[y{i}]")
                length += seg
            else:
                d = j["d"]
                parts.append(f"[{v}][v{i}]xfade=transition={transitions.XFADE[j['tr']]}:duration={d:.3f}"
                             f":offset={length - d:.3f}[x{i}]")
                if audio:
                    parts.append(f"[{a_}][a{i}]acrossfade=d={d:.3f}:c1=tri:c2=tri[y{i}]")
                length += seg - d
            v, a_ = f"x{i}", f"y{i}"
        parts.append(f"[{v}]null[v]")
        if audio:
            parts.append(f"[{a_}]anull[a]")
    _run(["ffmpeg", "-y", "-loglevel", "error", "-i", cut, "-filter_complex", ";".join(parts), "-map", "[v]",
          *(["-map", "[a]", "-c:a", "aac", "-b:a", "256k"] if audio else []),
          "-c:v", "libx264", "-preset", "veryfast", "-crf", "12", out], cancel)


def _encode(cmd: list, audio: list, opts: RenderOptions, out_path: Path, cancel: Callable[[], bool]) -> None:
    """Final encode (run in out_path's folder) into a temp file that replaces `out_path` only once
    it is complete, so a failed or cancelled re-render keeps the last good video. NVENC first,
    x264 when the GPU encoder fails (GPU busy, old driver)."""
    out = out_path.parent
    part = f"_{out_path.stem}_new.mp4"
    try:
        try:
            _run([*cmd, *video_encoder(opts), *audio, part], cancel, cwd=out)
        except RuntimeError:
            if video_encoder(opts)[1] != "h264_nvenc":
                raise
            _run([*cmd, *video_encoder(opts, allow_gpu=False), *audio, part], cancel, cwd=out)
        (out / part).replace(out_path)
    finally:
        (out / part).unlink(missing_ok=True)


def _retime(path: Path, speeds: list, freezes: list, opts: RenderOptions, fps: float,
            cancel: Callable[[], bool]) -> None:
    """Speed changes and freeze frames, as a last pass over the finished clip (finishing.retime)."""
    tmp = path.with_name(f"_{path.stem}_timed.mp4")
    run = lambda cmd: _run(cmd, cancel)  # noqa: E731
    try:
        try:
            finishing.retime(path, tmp, speeds, freezes, video_encoder(opts), run, fps, has_audio(path))
        except RuntimeError:
            if video_encoder(opts)[1] != "h264_nvenc":
                raise
            finishing.retime(path, tmp, speeds, freezes, video_encoder(opts, allow_gpu=False), run, fps, has_audio(path))
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def _working_copy(src: Path, s: float, dur: float, tmp: Path, opts: RenderOptions, cancel: Callable[[], bool]) -> None:
    """Near-lossless copy of [s, s + dur] of the source, so the final encode is the only one
    that costs quality."""
    fast = "ultrafast" if opts.preset == "ultrafast" else "veryfast"
    _run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{s:.2f}", "-i", src, "-t", f"{dur:.2f}",
          "-c:v", "libx264", "-preset", fast, "-crf", "12", "-c:a", "aac", "-b:a", "256k", tmp], cancel)


def _clean_up(tmp: Path, joined: Path, words: list, s: float, e: float, style: dict, chunks: list,
              cancel: Callable[[], bool], src: Optional[Path] = None,
              cuts_doc: Optional[dict] = None) -> tuple[Optional[list], list, float, list]:
    """Cut filler words / long pauses and the parts you deleted (`cuts_doc` = the clip layout's
    {cuts, keep, joins}) out of the working copy (in place), with each join's transition, and
    move the caption chunks onto the shorter clip.
    Returns (kept source ranges or None, chunks, new end, zoom steps of jump cuts)."""
    from .. import transitions
    cuts_doc = cuts_doc or {}
    loud = None
    if style.get("cut_silence") and src is not None:
        loud = motion.loud_grid(src, s, e, styles.LOUD_HOP)
    cuts = styles.clip_cuts(words, s, e, style, loud, cuts_doc.get("cuts"), cuts_doc.get("keep"))
    if not cuts:
        return None, chunks, e, []
    keeps = styles.keep_ranges(s, e, cuts)
    joins = transitions.plan(keeps, cuts_doc.get("cuts"), style, cuts_doc.get("joins"))
    apply_cuts(tmp, [(a - s, b - s) for a, b in keeps], joined, cancel, joins)
    joined.replace(tmp)
    chunks = styles.remap_chunks(chunks, s, keeps, bool(style.get("cut_fillers")))
    return keeps, chunks, s + sum(b - a for a, b in keeps), transitions.zoom_steps(keeps, joins)


def render_clip(src: Path, segs, start: float, end: float, title: str, out_path: Path,
                opts: RenderOptions, cancel: Callable[[], bool] = lambda: False,
                style: Optional[dict] = None, captions: Optional[list] = None,
                fonts: Optional[Path] = None, analysis: Optional[dict] = None,
                upscaler: Optional[Path] = None, punches: Optional[list] = None,
                music: Optional[Path] = None, cards: Optional[list] = None,
                cuts: Optional[dict] = None) -> Path:
    """Cut [start, end] from src into a 1080x1920 captioned clip at out_path.

    `style` is a resolved caption style (styles.resolve_style), `captions` the user's edited
    caption lines (None = automatic), `fonts` a folder of font files for libass, `analysis`
    the framing analysis (reframe.analyse) of a stretch covering the clip, made here if missing,
    `upscaler` the folder for the Real-ESRGAN tool (opts.upscale), `punches` the zoom punch
    times (source seconds, style["motion"]) and `music` the background music file.
    `cards` are an edit's number cards [{t, text}] (edits.cards, source seconds).
    `cuts` is the clip's {cuts, keep}: parts deleted by hand, automatic cuts restored."""
    from dataclasses import replace
    out = out_path.parent
    out.mkdir(parents=True, exist_ok=True)
    s = max(0.0, start - opts.pad)
    e = end + opts.pad
    dur = e - s
    stem = out_path.stem
    tmp = out / f"_{stem}_cut.mp4"
    ass_name = f"_{stem}.ass"
    cmd_name = f"_{stem}_cam.txt"
    bed_name = f"_{stem}_bed.wav"
    audio = ["-c:a", "aac", "-b:a", "192k", "-pix_fmt", "yuv420p", "-movflags", "+faststart"]
    try:
        _working_copy(src, s, dur, tmp, opts, cancel)
        if style is None:  # old callers: build a style from the render options
            style = styles.resolve_style({"size": opts.font_size, "words": opts.words,
                                          "highlight_mode": "color" if opts.highlight else "none"})
        an = analysis
        if an is None or not an.get("n"):
            an = reframe.analyse(src, s, e, cancel)
        # webcam layouts with no box: the detected one (else those shots follow the face)
        if not opts.cam and an.get("cam") and an.get("cam_kind") == "cam":
            opts = replace(opts, cam=an["cam"])
        plan = plan_shots(opts, an, s, e)
        # captions on the seam when most of the clip has two panels
        two = sum(p["b"] - p["a"] for p in plan if p["mode"] in ("split", "duo"))
        if opts.seam and two > (e - s) / 2:
            duo = sum(p["b"] - p["a"] for p in plan if p["mode"] == "duo") > two / 2
            style = {**style, "position": 50.0 if duo else round(_clamp(opts.split, 0.2, 0.7) * 100, 1)}
        chunks = styles.effective_chunks(segs, s, e, style["words"], captions)
        # clean-up: cut filler words / long pauses, then move the captions onto the shorter clip
        words = [w for seg in segs for w in seg.get("words", [])]
        keeps, chunks, e, jump = _clean_up(tmp, out / f"_{stem}_joined.mp4", words, s, e, style, chunks, cancel,
                                           src, cuts)
        dur = e - s
        # motion & sound on the clip's own timeline (after the clean-up cuts)
        def inside(t: float) -> bool:
            return s <= t <= e if keeps is None else any(a <= t <= b for a, b in keeps)
        def local(t: float) -> float:
            return (styles.remap_time(t, s, keeps) if keeps else t) - s
        dur_out = e - s
        # finishing: speed / volume of pieces, freeze frames, text boxes (finishing.py)
        lay = cuts or {}
        def to_out(rng):
            return [(oa, ob, k) for a, b, k in rng for oa, ob in finishing.out_ranges(a, b, keeps, s, local)]
        speeds_out = to_out(finishing.piece_values(start, end, lay.get("splits"), lay.get("speeds")))
        vols_out = to_out(finishing.piece_values(start, end, lay.get("splits"), lay.get("volumes")))
        freezes_out = [(round(local(float(f["t"])), 3), float(f["d"])) for f in lay.get("freezes") or []
                       if inside(float(f["t"])) and start <= float(f["t"]) <= end]
        texts = lay.get("texts") or []
        pts = [local(p) for p in (punches or []) if inside(p)] if style.get("motion", "off") in motion.ZOOM else []
        pts = [p for p in pts if 0 <= p < dur_out - 0.2]
        spoken = [{"s": local(w["s"]), "e": local(w["e"])} for w in words if w["e"] > s and w["s"] < e]
        bed = motion.bed_track(dur_out, style, pts, spoken, music)
        if bed is not None:
            motion.write_wav(out / bed_name, bed)
        hook_emojis, hook_words = styles.split_hook(title) if opts.title else ([], "")
        ass = with_watermark(styles.build_ass(chunks, s, e, hook_words, style, opts.captions),
                             opts, (OUT_W, OUT_H), style)
        if cards:
            from .. import edits
            ass = edits.add_cards(ass, [{**c, "t": local(c["t"]) + s} for c in cards if inside(c["t"])], s,
                                  font=style.get("title_font") or opts.font)
        ass = finishing.add_texts(ass, texts, lambda rel: local(start + rel), dur_out, (OUT_W, OUT_H),
                                  style.get("title_font") or opts.font)
        (out / ass_name).write_text(ass, encoding="utf-8")
        if opts.upscale and upscaler is not None:
            if upscale_video(tmp, upscaler, cancel):  # the picture is now twice as big: same fractions, more pixels
                an = {**an, "W": an["W"] * 2, "H": an["H"] * 2}
        # one chain per stretch of the same layout, joined back together
        segments = _out_segments(plan, s, keeps)
        fps = probe_fps(tmp) or 30.0
        paths: dict = {}
        chains = []
        n = len(segments)
        for k, sg in enumerate(segments):
            spec = sg["spec"]
            cmd_file = None
            if _follows(spec):
                if cancel():
                    raise Cancelled()
                kind = spec["mode"]
                if kind not in paths:
                    paths[kind] = (reframe.camera_path(an, opts.subject, ignore_faces=kind == "action")["path"]
                                   if an.get("n") else [])
                zoom = _clamp(float((spec.get("frame") or {}).get("zoom") or 1.0), 1.0, 4.0)
                cmd_file = f"{cmd_name[:-4]}{k}.txt"
                (out / cmd_file).write_text(camera_commands(an, paths[kind], 0, 0, fps, sg["spans"], zoom,
                                                            f"crop@cam{k}"), encoding="utf-8")
            inp = "0:v" if n == 1 else f"i{k}"
            chains.append(seg_chain(spec, opts, an, inp, "base" if n == 1 else f"l{k}", k, cmd_file))
        if n > 1:
            split = f"[0:v]split={n}" + "".join(f"[s{k}]" for k in range(n))
            trims = [f"[s{k}]trim=start={sg['oa']:.4f}:end={sg['ob']:.4f},setpts=PTS-STARTPTS[i{k}]"
                     for k, sg in enumerate(segments)]
            join = "".join(f"[l{k}]" for k in range(n)) + f"concat=n={n}:v=1:a=0[base]"
            layout = ";".join([split, *trims, *chains, join])
        else:
            layout = chains[0]
        fontsdir = f":fontsdir={_filter_path(fonts, out)}" if fonts else ""
        subs = (f"ass={ass_name}{fontsdir}" if (opts.captions or (title and opts.title) or opts.watermark or cards or texts)
                else "null")
        specs = image_specs(opts, lambda rel: local(start + rel))
        spec = hook_emoji_spec(hook_emojis, style, out / f"_{stem}_emoji.png", bool(hook_words))
        if spec:
            specs.append(spec)
        images = [x for sp in specs for x in ("-loop", "1", "-i", str(sp["path"]))]
        colour = finishing.color_filter(style)
        cchain, top = (f"[base]{colour}[col]", "col") if colour else ("", "base")
        zchain, top = motion.zoom_chain(top, pts, style.get("motion", "off"), fps, OUT_W, OUT_H, jump)
        broll_args, bchain, top = finishing.broll_chain(top, opts.broll, lambda rel: local(start + rel), dur_out,
                                                         1 + len(specs), colour, (OUT_W, OUT_H))
        chain, top = image_chain(top, specs, 1)
        pchain, top = progress_chain(top, style, dur)
        graph = layout + "".join(";" + x for x in (cchain, zchain, bchain, chain, pchain) if x) + f";[{top}]{subs}[v]"
        amap = ["-map", "0:a?"]
        extra = []
        sound = has_audio(tmp)
        orig = "0:a"
        afilter = finishing.audio_filter(lay, style, vols_out) if sound else ""
        if afilter:
            graph += f";[0:a]{afilter}[orig]"
            orig = "orig"
            amap = ["-map", "[orig]"]
        if bed is not None:
            k = 1 + len(specs) + sum(1 for x in broll_args if x == "-i")
            extra = ["-i", bed_name]
            graph += (f";[{orig}][{k}:a]amix=inputs=2:duration=first:dropout_transition=0,volume=2[aout]"
                      if sound else f";[{k}:a]anull[aout]")
            amap = ["-map", "[aout]"]
        cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", tmp.name, *images, *broll_args, *extra,
               "-filter_complex", graph, "-map", "[v]", *amap, "-shortest"]
        _encode(cmd, audio, opts, out_path, cancel)
        if speeds_out or freezes_out:
            _retime(out_path, speeds_out, freezes_out, opts, fps, cancel)
    finally:
        tmp.unlink(missing_ok=True)
        (out / ass_name).unlink(missing_ok=True)
        (out / bed_name).unlink(missing_ok=True)
        (out / f"_{stem}_emoji.png").unlink(missing_ok=True)
        for f in out.glob(f"{cmd_name[:-4]}*.txt"):
            f.unlink(missing_ok=True)
    return out_path


X_W, X_H = 1080, 1350   # 4:5, the tallest shape X's feed shows in full


def x_layout(src_w: int, src_h: int, headline: str, style: dict) -> dict:
    """Where everything goes on the 1080x1350 X frame: the headline bar on top, the whole
    (bar-free) video under it, and the captions in the space left below (or over the video)."""
    size = styles.x_headline_size(headline)
    lines = styles.x_headline_lines(headline, size) if headline.strip() else 0
    head = _even(min(460, lines * size * 1.22 + 96)) if lines else 0
    zone_h = X_H - head
    k = min(X_W / src_w, zone_h / src_h)
    vw, vh = _even(src_w * k), _even(src_h * k)
    landscape = src_w >= src_h
    vy = head if landscape else head + (zone_h - vh) // 2
    band = X_H - (vy + vh)
    cap_y = vy + vh + band // 2 if band >= 200 else int(X_H - max(170, zone_h * 0.18))
    return {"head": head, "head_size": size, "vw": vw, "vh": vh, "vx": (X_W - vw) // 2, "vy": vy, "cap_y": cap_y}


def render_x_clip(src: Path, segs, start: float, end: float, headline: str, out_path: Path,
                  opts: RenderOptions, cancel: Callable[[], bool] = lambda: False,
                  style: Optional[dict] = None, captions: Optional[list] = None,
                  fonts: Optional[Path] = None, analysis: Optional[dict] = None,
                  cuts: Optional[dict] = None) -> Path:
    """The X version of a clip: a 4:5 "headline post". The hook title sits in a bar on top
    (the campaign's hook title colours), the full uncropped video below it, the captions in the
    space under the video. Same cut, same captions and same clean-up cuts as the vertical clip."""
    out = out_path.parent
    out.mkdir(parents=True, exist_ok=True)
    style = style or styles.resolve_style()
    headline = styles.split_hook(headline)[1]  # the bar shows words only (no colour emojis in libass)
    s, e = max(0.0, start - opts.pad), end + opts.pad
    stem = out_path.stem
    tmp, ass_name = out / f"_{stem}_xcut.mp4", f"_{stem}_x.ass"
    try:
        _working_copy(src, s, e - s, tmp, opts, cancel)
        chunks = styles.effective_chunks(segs, s, e, style["words"], captions)
        words = [w for seg in segs for w in seg.get("words", [])]
        s_end = e
        _keeps, chunks, e, _jump = _clean_up(tmp, out / f"_{stem}_xjoined.mp4", words, s, e, style, chunks,
                                             cancel, src, cuts)
        lay = cuts or {}

        def local(t: float) -> float:
            return (styles.remap_time(t, s, _keeps) if _keeps else t) - s

        def inside(t: float) -> bool:
            return s <= t <= s_end if _keeps is None else any(a <= t <= b for a, b in _keeps)

        def to_out(rng):
            return [(oa, ob, k) for a, b, k in rng for oa, ob in finishing.out_ranges(a, b, _keeps, s, local)]
        speeds_out = to_out(finishing.piece_values(start, end, lay.get("splits"), lay.get("speeds")))
        vols_out = to_out(finishing.piece_values(start, end, lay.get("splits"), lay.get("volumes")))
        freezes_out = [(round(local(float(f["t"])), 3), float(f["d"])) for f in lay.get("freezes") or []
                       if inside(float(f["t"])) and start <= float(f["t"]) <= end]
        W, H = reframe.probe_size(tmp)
        bars = (analysis or {}).get("bars") or {"x": 0.0, "y": 0.0, "w": 1.0, "h": 1.0}
        bx, by = int(bars["x"] * W) // 2 * 2, int(bars["y"] * H) // 2 * 2
        bw, bh = _even(min(W - bx, bars["w"] * W)), _even(min(H - by, bars["h"] * H))
        xl = x_layout(bw, bh, headline, style)
        (out / ass_name).write_text(with_watermark(styles.build_x_ass(chunks, s, e, headline, style, xl, opts.captions),
                                                   opts, (X_W, X_H), style), encoding="utf-8")
        bar = "0x" + str(style.get("title_bg") or "#FFFFFF").lstrip("#")
        colour = finishing.color_filter(style)
        graph = (f"[0:v]crop={bw}:{bh}:{bx}:{by}{',' + colour if colour else ''},split[a][b];"
                 f"[a]scale=270:338:force_original_aspect_ratio=increase,crop=270:338,gblur=sigma=14,"
                 f"eq=brightness=-0.18,scale={X_W}:{X_H}[bg];"
                 f"[b]scale={xl['vw']}:{xl['vh']}:flags=lanczos[fg];"
                 f"[bg][fg]overlay={xl['vx']}:{xl['vy']},format=yuv420p[base]")
        top = "base"
        if xl["head"]:
            graph += f";[base]drawbox=x=0:y=0:w={X_W}:h={xl['head']}:color={bar}:t=fill[hd]"
            top = "hd"
        broll_args, bchain, top = finishing.broll_chain(top, opts.broll, lambda rel: local(start + rel), e - s, 1,
                                                         colour, (xl["vw"], xl["vh"]), (xl["vx"], xl["vy"]))
        if bchain:
            graph += ";" + bchain
        nb = sum(1 for x in broll_args if x == "-i")
        logo = logo_spec(opts)
        images = ["-loop", "1", "-i", str(logo["path"])] if logo else []
        if logo:
            lchain, top = image_chain(top, [logo], 1 + nb)
            graph += ";" + lchain
        fontsdir = f":fontsdir={_filter_path(fonts, out)}" if fonts else ""
        graph += f";[{top}]ass={ass_name}{fontsdir},setsar=1[v]"
        afilter = finishing.audio_filter(lay, style, vols_out) if has_audio(tmp) else ""
        if afilter:
            graph += f";[0:a]{afilter}[orig]"
        cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", tmp.name, *broll_args, *images, "-filter_complex", graph,
               "-map", "[v]", "-map", "[orig]" if afilter else "0:a?", *(["-shortest"] if logo else [])]
        audio = ["-c:a", "aac", "-b:a", "192k", "-pix_fmt", "yuv420p", "-movflags", "+faststart"]
        _encode(cmd, audio, opts, out_path, cancel)
        if speeds_out or freezes_out:
            _retime(out_path, speeds_out, freezes_out, opts, probe_fps(out_path) or 30.0, cancel)
    finally:
        tmp.unlink(missing_ok=True)
        (out / ass_name).unlink(missing_ok=True)
    return out_path
