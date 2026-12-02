"""Reframing: look at a stretch of the source once (faces, who is talking, shot changes,
black bars, the streamer's webcam) and turn it into a steady 9:16 camera path.

`analyse()` is the slow part (it decodes the video at 10 frames a second and runs a face
detector), so its result is cached as JSON next to the job. `camera_path()` is cheap and
runs again whenever the user forces a person to follow.

All positions are fractions (0-1) of the full source frame; times are seconds in the source.
"""
from __future__ import annotations

import json
import math
import subprocess
from pathlib import Path
from typing import Callable, Optional

import numpy as np

VERSION = 2
SAMPLE_FPS = 10
ANALYSIS_H = 540
MODEL = Path(__file__).parent / "models" / "face_detection_yunet_2023mar.onnx"

Cancel = Callable[[], bool]


class Cancelled(Exception):
    """Raised when the user cancels a job mid-step."""


# ----------------------------------------------------------------- decoding
def probe_size(path) -> tuple[int, int]:
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                        "stream=width,height", "-of", "csv=p=0:s=x", str(path)],
                       capture_output=True, text=True).stdout.strip().splitlines()
    try:
        w, h = (int(v) for v in r[0].split("x")[:2])
        return w, h
    except (IndexError, ValueError):
        return 1920, 1080


def read_frames(src, a: float, b: float, cancel: Cancel = lambda: False,
                height: int = ANALYSIS_H, fps: int = SAMPLE_FPS):
    """Yield BGR frames of [a, b] at `fps`, scaled to `height` (ffmpeg decodes, so any codec works)."""
    w, h = probe_size(src)
    height = min(height, h - h % 2)
    sw = max(2, int(round(w * height / h / 2)) * 2)
    p = subprocess.Popen(["ffmpeg", "-loglevel", "error", "-ss", f"{a:.3f}", "-i", str(src), "-t", f"{b - a:.3f}",
                          "-an", "-vf", f"fps={fps},scale={sw}:{height}", "-f", "rawvideo", "-pix_fmt", "bgr24", "-"],
                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    size = sw * height * 3
    assert p.stdout is not None
    try:
        while True:
            if cancel():
                raise Cancelled()
            buf = p.stdout.read(size)
            if len(buf) < size:
                break
            yield np.frombuffer(buf, np.uint8).reshape(height, sw, 3)
    finally:
        p.kill()
        p.wait()


def loudness(src, a: float, b: float, n: int, fps: int = SAMPLE_FPS) -> np.ndarray:
    """0-1 loudness per sample (1 = loud speech). All ones if there is no audio."""
    rate = 8000
    raw = subprocess.run(["ffmpeg", "-loglevel", "error", "-ss", f"{a:.3f}", "-i", str(src), "-t", f"{b - a:.3f}",
                          "-vn", "-ac", "1", "-ar", str(rate), "-f", "s16le", "-"],
                         capture_output=True).stdout
    pcm = np.frombuffer(raw, np.int16).astype(np.float32)
    if pcm.size < rate // fps:
        return np.ones(n, np.float32)
    step = rate // fps
    m = min(n, pcm.size // step)
    rms = np.sqrt((pcm[: m * step].reshape(m, step) ** 2).mean(axis=1))
    ref = float(np.percentile(rms, 95)) or 1.0
    out = np.ones(n, np.float32) * 0.0
    out[:m] = np.clip(rms / ref, 0, 1)
    return out


# ----------------------------------------------------------------- faces
class FaceDetector:
    """YuNet (OpenCV's small DNN face detector, bundled) with landmarks; Haar as a fallback."""

    def __init__(self, w: int, h: int):
        import cv2
        self.cv2 = cv2
        self.yunet = None
        self.haar = None
        if hasattr(cv2, "FaceDetectorYN") and MODEL.exists():
            try:
                self.yunet = cv2.FaceDetectorYN.create(str(MODEL), "", (w, h), 0.72, 0.3, 50)
            except cv2.error:
                self.yunet = None
        if self.yunet is None and hasattr(cv2, "CascadeClassifier"):
            self.haar = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")

    def __call__(self, frame) -> list[dict]:
        """[{x, y, w, h (px), score, lm: [(x, y) * 5] or None}]"""
        h, w = frame.shape[:2]
        if self.yunet is not None:
            self.yunet.setInputSize((w, h))
            _, faces = self.yunet.detect(frame)
            out = []
            for f in faces if faces is not None else []:
                x, y, fw, fh = (float(v) for v in f[:4])
                if fw < 8 or fh < 8:
                    continue
                lm = [(float(f[4 + 2 * i]), float(f[5 + 2 * i])) for i in range(5)]
                out.append({"x": x, "y": y, "w": fw, "h": fh, "score": float(f[14]), "lm": lm})
            return out
        if self.haar is not None:
            gray = self.cv2.cvtColor(frame, self.cv2.COLOR_BGR2GRAY)
            found = self.haar.detectMultiScale(gray, 1.1, 5, minSize=(20, 20))
            return [{"x": float(x), "y": float(y), "w": float(fw), "h": float(fh), "score": 0.8, "lm": None}
                    for x, y, fw, fh in (found if len(found) else [])]
        return []


def mouth_patch(gray, f: dict) -> Optional[np.ndarray]:
    """A small normalised picture of the mouth, to measure how much it moves."""
    import cv2
    x, y, w, h = f["x"], f["y"], f["w"], f["h"]
    if f.get("lm"):
        (_, ny), (rx, ry), (lx, ly) = f["lm"][2], f["lm"][3], f["lm"][4]
        my = (ry + ly) / 2
        x0, x1 = min(rx, lx) - 0.12 * w, max(rx, lx) + 0.12 * w
        y0, y1 = (ny + my) / 2, my + 0.2 * h
    else:
        x0, x1, y0, y1 = x + 0.25 * w, x + 0.75 * w, y + 0.62 * h, y + 0.95 * h
    H, W = gray.shape
    x0, x1 = int(max(0, x0)), int(min(W, x1))
    y0, y1 = int(max(0, y0)), int(min(H, y1))
    if x1 - x0 < 4 or y1 - y0 < 3:
        return None
    p = cv2.resize(gray[y0:y1, x0:x1], (24, 12), interpolation=cv2.INTER_AREA).astype(np.float32)
    return (p - p.mean()) / (p.std() + 6.0)


# ----------------------------------------------------------------- frame-level helpers
def content_box(frames: list[np.ndarray]) -> dict:
    """Area inside black bars (letterbox / pillarbox) as fractions of the frame."""
    full = {"x": 0.0, "y": 0.0, "w": 1.0, "h": 1.0}
    if not frames:
        return full
    pick = frames[:: max(1, len(frames) // 30)]
    mx = np.max(np.stack([f.max(axis=2) for f in pick]), axis=0).astype(np.float32)
    H, W = mx.shape
    rows = np.where(mx.mean(axis=1) > 24)[0]
    cols = np.where(mx.mean(axis=0) > 24)[0]
    if rows.size == 0 or cols.size == 0:
        return full
    y0, y1 = rows[0], rows[-1] + 1
    x0, x1 = cols[0], cols[-1] + 1
    if y0 < H * 0.02:
        y0 = 0
    if H - y1 < H * 0.02:
        y1 = H
    if x0 < W * 0.02:
        x0 = 0
    if W - x1 < W * 0.02:
        x1 = W
    if (y1 - y0) < H * 0.4 or (x1 - x0) < W * 0.4:
        return full  # probably just a dark scene
    return {"x": round(float(x0) / W, 4), "y": round(float(y0) / H, 4),
            "w": round(float(x1 - x0) / W, 4), "h": round(float(y1 - y0) / H, 4)}


def shot_cuts(hists: list[np.ndarray], fps: int = SAMPLE_FPS) -> list[int]:
    """Sample indexes where a new shot starts (hard cuts)."""
    import cv2
    cuts: list[int] = []
    diffs = [0.0] + [float(cv2.compareHist(hists[i - 1], hists[i], cv2.HISTCMP_BHATTACHARYYA))
                     for i in range(1, len(hists))]
    for i in range(2, len(diffs)):
        base = float(np.median(diffs[max(1, i - 15):i]))
        if diffs[i] > 0.42 and diffs[i] > base * 3 + 0.1 and (not cuts or i - cuts[-1] >= fps * 0.6):
            cuts.append(i)
    return cuts


# ----------------------------------------------------------------- webcam
def find_cam(frames: list[np.ndarray], dets: list[list[dict]]) -> tuple[Optional[dict], str]:
    """The streamer's webcam box as fractions, and what was found: cam | fullcam | none.

    The webcam is where the same face stays put across the clip; its edges are the lines
    around that face that stay still while the game behind keeps changing."""
    import cv2
    if not frames:
        return None, "none"
    H, W = frames[0].shape[:2]
    pts = [(f["x"] + f["w"] / 2, f["y"] + f["h"] / 2, f) for d in dets for f in d]
    if not pts:
        return None, "none"
    groups: list[list] = []
    for cx, cy, f in sorted(pts, key=lambda p: -p[2]["w"]):
        group = [p for p in pts if abs(p[0] - cx) < f["w"] * 0.6 and abs(p[1] - cy) < f["h"] * 0.6]
        if not any(g[0] in group for g in groups):
            groups.append(group)
    steady = [g for g in groups if len(g) >= max(2, len(frames) * 0.3)]
    if not steady:
        return None, "none"
    # a webcam face is small and stays put; a big face means the camera is the whole picture
    small = [g for g in steady if float(np.median([p[2]["h"] for p in g])) <= H * 0.28]
    if not small:
        return None, "fullcam"
    best = max(small, key=len)
    fx = float(np.median([p[2]["x"] for p in best]))
    fy = float(np.median([p[2]["y"] for p in best]))
    fw = float(np.median([p[2]["w"] for p in best]))
    fh = float(np.median([p[2]["h"] for p in best]))
    pick = frames[:: max(1, len(frames) // 40)]
    static = np.mean(np.stack([cv2.Canny(cv2.cvtColor(f, cv2.COLOR_BGR2GRAY), 60, 160) > 0 for f in pick]), axis=0)

    def scan_cols(xs, y0, y1):
        y0, y1 = int(max(0, y0)), int(min(H, y1))
        for x in xs:
            if 1 <= x < W - 1 and y1 - y0 > 4:
                if static[y0:y1, x - 1:x + 2].max(axis=1).mean() > 0.55:
                    return x
        return None

    def scan_rows(ys, x0, x1):
        x0, x1 = int(max(0, x0)), int(min(W, x1))
        for y in ys:
            if 1 <= y < H - 1 and x1 - x0 > 4:
                if static[y - 1:y + 2, x0:x1].max(axis=0).mean() > 0.55:
                    return y
        return None

    vy0, vy1 = fy - 0.4 * fh, fy + 1.6 * fh
    hx0, hx1 = fx - 0.4 * fw, fx + 1.4 * fw
    left = scan_cols(range(int(fx - 0.5 * fw), int(fx - 5 * fw), -1), vy0, vy1)
    right = scan_cols(range(int(fx + 1.5 * fw), int(fx + fw + 5 * fw)), vy0, vy1)
    top = scan_rows(range(int(fy - 0.4 * fh), int(fy - 3.5 * fh), -1), hx0, hx1)
    bottom = scan_rows(range(int(fy + 1.4 * fh), int(fy + fh + 5 * fh)), hx0, hx1)
    # fallback box: a webcam-sized rectangle around the face
    cx, cy = fx + fw / 2, fy + fh / 2
    gw, gh = min(W, fw * 3.4), min(H, fh * 2.8)
    gx0 = min(max(0.0, cx - gw / 2), W - gw)
    gy0 = min(max(0.0, cy - gh * 0.45), H - gh)
    near = lambda v, edge, lim: v is None and abs(edge) < lim  # noqa: E731
    x0 = left if left is not None else (0 if near(left, fx, 5 * fw) and fx < 5 * fw else gx0)
    x1 = right if right is not None else (W if W - (fx + fw) < 5 * fw else gx0 + gw)
    y0 = top if top is not None else (0 if fy < 3.5 * fh else gy0)
    y1 = bottom if bottom is not None else (H if H - (fy + fh) < 5 * fh else gy0 + gh)
    bw, bh = x1 - x0, y1 - y0
    ok = (bw > fw * 1.2 and bh > fh * 1.2 and 0.45 < bw / max(bh, 1) < 3.2 and bw * bh < W * H * 0.6)
    sides = sum(v is not None for v in (left, right, top, bottom)) if ok else 0
    if not ok:
        x0, y0, bw, bh = gx0, gy0, gw, gh
    # a webcam overlay has a visible frame and/or sits over something that keeps changing
    # (gameplay, a screen); a person in a still room (podcast, vlog) is not a webcam
    grays = [cv2.cvtColor(f, cv2.COLOR_BGR2GRAY).astype(np.int16) for f in pick]
    if len(grays) >= 2:
        diff = np.mean([np.abs(grays[i] - grays[i - 1]) for i in range(1, len(grays))], axis=0)
        mask = np.ones(diff.shape, bool)
        mask[int(y0):int(y0 + bh), int(x0):int(x0 + bw)] = False
        busy = float(diff[mask].mean()) if mask.any() else 0.0
        if not (sides >= 3 or (sides >= 2 and busy >= 4) or busy >= 8):
            return None, "none"
    return {"x": round(float(x0) / W, 4), "y": round(float(y0) / H, 4),
            "w": round(float(bw) / W, 4), "h": round(float(bh) / H, 4)}, "cam"


# ----------------------------------------------------------------- analysis
def analyse(src, a: float, b: float, cancel: Cancel = lambda: False,
            progress: Callable[[float], None] = lambda f: None) -> dict:
    """Faces (tracked per person, with how much each one talks), shot cuts, black bars,
    motion and the webcam box for [a, b] of `src`."""
    import cv2
    W, H = probe_size(src)
    frames: list[np.ndarray] = []
    det = None
    dets: list[list[dict]] = []
    hists: list[np.ndarray] = []
    motion: list[Optional[float]] = []
    detail: list[list[float]] = []
    prev_small = None
    total = max(1, int((b - a) * SAMPLE_FPS))
    grays = []
    for i, fr in enumerate(read_frames(src, a, b, cancel)):
        if det is None:
            det = FaceDetector(fr.shape[1], fr.shape[0])
        frames.append(fr)
        dets.append(det(fr))
        gray = cv2.cvtColor(fr, cv2.COLOR_BGR2GRAY)
        grays.append(gray)
        small = cv2.resize(fr, (128, max(2, int(128 * fr.shape[0] / fr.shape[1]))), interpolation=cv2.INTER_AREA)
        hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
        h = cv2.calcHist([hsv], [0, 1], None, [16, 8], [0, 180, 0, 256])
        hists.append(cv2.normalize(h, h).flatten())
        sg = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY).astype(np.float32)
        if prev_small is not None:
            d = np.abs(sg - prev_small)
            col = (d * d).sum(axis=0)
            tot = float(col.sum())
            motion.append(float((col * np.arange(col.size)).sum() / tot / col.size) if tot > 2e4 else None)
        else:
            motion.append(None)
        prev_small = sg
        # how much fine detail (text, UI) each third of the picture has: a screen recording or a
        # chat-heavy stream has it everywhere, so Auto shows the whole picture instead of a crop
        ed = cv2.Canny(cv2.cvtColor(small, cv2.COLOR_BGR2GRAY), 80, 200) > 0
        third = max(1, ed.shape[1] // 3)
        detail.append([round(float(ed[:, k * third:(k + 1) * third].mean()), 3) for k in range(3)])
        if i % 10 == 0:
            progress(min(0.95, i / total))
    n = len(frames)
    if n == 0:
        raise RuntimeError("could not read the video for framing")
    fh_, fw_ = frames[0].shape[:2]
    bars = content_box(frames)
    cuts = shot_cuts(hists)
    loud = loudness(src, a, b, n)
    shot_of = np.zeros(n, int)
    for c in cuts:
        shot_of[c:] += 1

    # track faces inside each shot
    tracks: list[dict] = []
    for i in range(n):
        live = [t for t in tracks if t["shot"] == shot_of[i] and i - t["last"] <= 15]
        used: set[int] = set()
        for f in sorted(dets[i], key=lambda f: -f["w"]):
            cx, cy = f["x"] + f["w"] / 2, f["y"] + f["h"] / 2
            best, bd = None, 1e9
            for t in live:
                if id(t) in used:
                    continue
                lx, ly, lw = t["cur"]
                d = math.hypot(cx - lx, cy - ly)
                if d < 0.7 * max(lw, f["w"]) and 0.55 < f["w"] / lw < 1.8 and d < bd:
                    best, bd = t, d
            if best is None:
                best = {"id": len(tracks), "shot": int(shot_of[i]), "pts": [], "last": i, "patch": None, "pi": -9}
                tracks.append(best)
            used.add(id(best))
            patch = mouth_patch(grays[i], f)
            mv = 0.0
            if patch is not None and best["patch"] is not None and i - best["pi"] <= 2:
                mv = float(np.abs(patch - best["patch"]).mean())
            if patch is not None:
                best["patch"], best["pi"] = patch, i
            best["cur"] = (cx, cy, f["w"])
            best["last"] = i
            talk = mv * (0.25 + 0.75 * float(loud[i]))
            best["pts"].append([round(a + i / SAMPLE_FPS, 2), round(f["x"] / fw_, 4), round(f["y"] / fh_, 4),
                                round(f["w"] / fw_, 4), round(f["h"] / fh_, 4), round(talk, 4)])
    tracks = [{"id": k, "shot": t["shot"], "f": t["pts"]} for k, t in
              enumerate(t for t in tracks if len(t["pts"]) >= 3)]
    cam, cam_kind = find_cam(frames, dets)
    progress(1.0)
    return {"v": VERSION, "a": round(a, 2), "b": round(b, 2), "W": W, "H": H, "fps": SAMPLE_FPS, "n": n,
            "bars": bars, "cuts": [round(a + c / SAMPLE_FPS, 2) for c in cuts], "tracks": tracks,
            "motion": [None if m is None else round(m, 4) for m in motion], "detail": detail,
            "cam": cam, "cam_kind": cam_kind}


def cached_analysis(folder: Path, src, a: float, b: float, cancel: Cancel = lambda: False,
                    progress: Callable[[float], None] = lambda f: None) -> dict:
    """analyse() with a cache: any saved analysis covering [a, b] is reused."""
    folder.mkdir(parents=True, exist_ok=True)
    for p in sorted(folder.glob("framing_*.json")):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if d.get("v") == VERSION and d["a"] <= a + 0.05 and d["b"] >= b - 0.05:
            return d
    d = analyse(src, a, b, cancel, progress)
    (folder / f"framing_{a:.1f}_{b:.1f}.json").write_text(json.dumps(d, separators=(",", ":")), encoding="utf-8")
    return d


# ----------------------------------------------------------------- camera path
def crop_size(an: dict, zoom: float = 1.0) -> tuple[float, float]:
    """Width and height of the 9:16 window as fractions of the full frame."""
    W, H, bars = an["W"], an["H"], an["bars"]
    ch = bars["h"] * H / max(1.0, zoom)
    cw = ch * 9 / 16
    if cw > bars["w"] * W:
        cw = bars["w"] * W / max(1.0, zoom) if zoom > 1 else bars["w"] * W
        ch = cw * 16 / 9
    return cw / W, ch / H


def _steady(targets: list[Optional[float]], snaps: list[bool], dz: float, lo: float, hi: float) -> list[float]:
    """Steady-cam: hold still while the target stays near the centre, glide when it leaves,
    jump at snaps (new shot / new speaker)."""
    n = len(targets)
    fill = [t for t in targets if t is not None]
    last = fill[0] if fill else (lo + hi) / 2
    tg = []
    for t in targets:
        last = t if t is not None else last
        tg.append(min(hi, max(lo, last)))
    out = [0.0] * n
    cam, moving = tg[0] if n else 0.5, False
    for i in range(n):
        d = tg[i] - cam
        if snaps[i] or i == 0:
            cam, moving = tg[i], False
        else:
            if not moving and abs(d) > dz:
                moving = True
            if moving:
                cam += max(-dz * 0.35, min(dz * 0.35, d * 0.22))
                if abs(tg[i] - cam) < dz * 0.25:
                    moving = False
        out[i] = cam
    # soften starts and stops (never across a snap)
    sm = out[:]
    for i in range(n):
        j0, j1 = i, i
        while j0 > max(0, i - 2) and not snaps[j0]:
            j0 -= 1
        while j1 < min(n - 1, i + 2) and not snaps[j1 + 1]:
            j1 += 1
        sm[i] = sum(out[j0:j1 + 1]) / (j1 - j0 + 1)
    return sm


def camera_path(an: dict, subject: Optional[dict] = None, ignore_faces: bool = False) -> dict:
    """Where the 9:16 window looks at every sample: follows whoever talks (or `subject`,
    a {t, x, y} point the user clicked), steady-cam style, snapping at cuts and speaker changes.

    Returns {"path": [[t, cx, cy, snap], ...], "speaker": [track id or -1 per sample]}."""
    n, fps, a = an["n"], an["fps"], an["a"]
    bars = an["bars"]
    cw, ch = crop_size(an)
    lo, hi = bars["x"] + cw / 2, bars["x"] + bars["w"] - cw / 2
    if lo > hi:
        lo = hi = bars["x"] + bars["w"] / 2
    cut_idx = {int(round((c - a) * fps)) for c in an["cuts"]}
    shot_of = [0] * n
    s = 0
    for i in range(n):
        if i in cut_idx:
            s += 1
        shot_of[i] = s
    by_shot: dict[int, list[dict]] = {}
    for t in ([] if ignore_faces else an["tracks"]):
        by_shot.setdefault(t["shot"], []).append(t)

    # the clicked person, and where they sit, to find them again in other shots
    forced_id, forced_pos = None, None
    if subject and subject.get("t") is not None:
        si = int(round((float(subject["t"]) - a) * fps))
        si = min(max(si, 0), n - 1)
        best, bd = None, 1e9
        for t in by_shot.get(shot_of[si], []):
            for p in t["f"]:
                if abs(p[0] - float(subject["t"])) < 0.6:
                    d = math.hypot(p[1] + p[3] / 2 - float(subject["x"]), p[2] + p[4] / 2 - float(subject["y"]))
                    if d < bd:
                        best, bd = t, d
        if best is not None and bd < 0.25:
            forced_id = best["id"]
            forced_pos = (float(np.mean([p[1] + p[3] / 2 for p in best["f"]])),
                          float(np.mean([p[2] + p[4] / 2 for p in best["f"]])))

    speaker = [-1] * n
    tx: list[Optional[float]] = [None] * n
    ty: list[Optional[float]] = [None] * n
    snaps = [i in cut_idx for i in range(n)]
    for shot in range(shot_of[-1] + 1 if n else 0):
        idx = [i for i in range(n) if shot_of[i] == shot]
        if not idx:
            continue
        i0 = idx[0]
        tr = by_shot.get(shot, [])
        at: dict[int, dict[int, list]] = {}
        for t in tr:
            at[t["id"]] = {int(round((p[0] - a) * fps)): p for p in t["f"]}
        if not tr:
            m = an.get("motion") or []
            mx = [m[i] if i < len(m) else None for i in idx]
            ema, out = None, []
            for v in mx:
                if v is not None:
                    ema = v if ema is None else ema * 0.9 + v * 0.1
                out.append(ema)
            for i, v in zip(idx, out):
                tx[i] = v
            continue
        maxa = max(p[3] * p[4] for t in tr for p in t["f"]) or 1e-6
        follow = None
        if forced_id is not None:
            if any(t["id"] == forced_id for t in tr):
                follow = forced_id
            elif forced_pos:
                near = min(tr, key=lambda t: math.hypot(np.mean([p[1] + p[3] / 2 for p in t["f"]]) - forced_pos[0],
                                                        np.mean([p[2] + p[4] / 2 for p in t["f"]]) - forced_pos[1]))
                if math.hypot(np.mean([p[1] + p[3] / 2 for p in near["f"]]) - forced_pos[0],
                              np.mean([p[2] + p[4] / 2 for p in near["f"]]) - forced_pos[1]) < 0.15:
                    follow = near["id"]
        ema = {t["id"]: 0.0 for t in tr}
        cur, since, chal, chal_n, missing = None, 0, None, 0, 0
        for k, i in enumerate(idx):
            scores = {}
            for t in tr:
                p = at[t["id"]].get(i)
                if p is None:
                    continue
                ema[t["id"]] = ema[t["id"]] * 0.85 + p[5] * 0.15
                size = math.sqrt(p[3] * p[4] / maxa)
                scores[t["id"]] = ema[t["id"]] * (0.4 + 0.6 * size) + 0.004 * size
            if follow is not None:
                pick = follow
            else:
                if cur is None and scores and k >= min(len(idx) - 1, 8):
                    cur = max(scores, key=scores.get)
                    since = 0
                pick = cur
                if cur is not None:
                    since += 1
                    if cur not in scores:
                        missing += 1
                    else:
                        missing = 0
                    best = max(scores, key=scores.get) if scores else None
                    if best is not None and best != cur:
                        cs = scores.get(cur, 0.0)
                        if missing > 10 or (scores[best] > cs * 1.4 + 0.01 and since > 15):
                            chal_n = chal_n + 1 if chal == best else 1
                            chal = best
                            if chal_n >= 6 or missing > 10:
                                cur, since, chal, chal_n, missing = best, 0, None, 0, 0
                                snaps[i] = True
                                pick = cur
                        else:
                            chal, chal_n = None, 0
            speaker[i] = pick if pick is not None else -1
        # the opening second, before a speaker is settled, frames the eventual first pick
        first = next((speaker[i] for i in idx if speaker[i] >= 0), None)
        for i in idx:
            if speaker[i] < 0 and first is not None:
                speaker[i] = first
            else:
                break
        for i in idx:
            sid = speaker[i]
            if sid < 0:
                continue
            pts = at.get(sid, {})
            p = pts.get(i)
            if p is None:  # briefly lost: nearest known position of this person
                near = min(pts, key=lambda j: abs(j - i)) if pts else None
                p = pts[near] if near is not None and abs(near - i) <= 20 else None
            if p is not None:
                tx[i] = p[1] + p[3] / 2
                ty[i] = p[2] + p[4] / 2
        snaps[i0] = True

    if not any(v is not None for v in tx):
        tx = [bars["x"] + bars["w"] / 2] * n
    cx = _steady(tx, snaps, cw * 0.2, lo, hi)
    vlo, vhi = bars["y"], bars["y"] + bars["h"]
    cy = _steady(ty, snaps, ch * 0.15, vlo, vhi) if any(v is not None for v in ty) else [bars["y"] + bars["h"] / 2] * n
    path = [[round(a + i / fps, 2), round(cx[i], 4), round(cy[i], 4), 1 if snaps[i] else 0] for i in range(n)]
    return {"path": path, "speaker": speaker}


def window_at(an: dict, path: list, t: float, zoom: float = 1.0) -> tuple[float, float, float, float]:
    """The 9:16 window (x, y, w, h as fractions) at source time t."""
    cw, ch = crop_size(an, zoom)
    if not path:
        cx, cy = 0.5, 0.5
    else:
        fps, a = an["fps"], an["a"]
        i = min(max(int((t - a) * fps), 0), len(path) - 1)
        j = min(i + 1, len(path) - 1)
        f = min(1.0, max(0.0, (t - path[i][0]) * fps))
        if path[j][3]:  # a snap: no blending into the next shot
            f = 0.0
        cx = path[i][1] + (path[j][1] - path[i][1]) * f
        cy = path[i][2] + (path[j][2] - path[i][2]) * f
    return clamp_window(an, cx, cy, cw, ch)


def clamp_window(an: dict, cx: float, cy: float, cw: float, ch: float) -> tuple[float, float, float, float]:
    bars = an["bars"]
    x = min(max(cx - cw / 2, bars["x"]), bars["x"] + bars["w"] - cw)
    y = min(max(cy - ch * 0.42, bars["y"]), bars["y"] + bars["h"] - ch)
    return max(0.0, x), max(0.0, y), cw, ch


# ----------------------------------------------------------------- shots and Auto
def shots(an: dict) -> list[dict]:
    """The shots of the analysed stretch: [{id, a, b}] in source seconds. A shot's id is the
    time of the cut that starts it ("0" for the first), so it survives re-analysis."""
    edges = [an["a"]] + [c for c in an["cuts"] if an["a"] < c < an["b"]] + [an["b"]]
    return [{"id": "0" if i == 0 else f"{edges[i]:.2f}", "a": edges[i], "b": edges[i + 1]}
            for i in range(len(edges) - 1)]


def _shot_samples(an: dict, a: float, b: float) -> range:
    fps, n = an["fps"], an["n"]
    return range(max(0, int(round((a - an["a"]) * fps))), min(n, int(round((b - an["a"]) * fps))))


def shot_tracks(an: dict, a: float, b: float) -> list[dict]:
    """Faces seen in [a, b] for at least a third of it: [{id, cx, cy, w, h, talk, seen}],
    median position (fractions), how much they talk and the share of the shot they are seen."""
    idx = _shot_samples(an, a, b)
    n = max(1, len(idx))
    out = []
    for t in an["tracks"]:
        pts = [p for p in t["f"] if a - 0.05 <= p[0] < b]
        if len(pts) < max(3, n * 0.33):
            continue
        out.append({"id": t["id"], "cx": float(np.median([p[1] + p[3] / 2 for p in pts])),
                    "cy": float(np.median([p[2] + p[4] / 2 for p in pts])),
                    "w": float(np.median([p[3] for p in pts])), "h": float(np.median([p[4] for p in pts])),
                    "talk": float(sum(p[5] for p in pts)), "seen": len(pts) / n})
    return out


def duo_windows(an: dict, a: float, b: float) -> Optional[list[list[float]]]:
    """Two-speaker stack: a window (x, y, w, h fractions, the 1080x960 panel shape) around each
    of the two main faces of the shot, left person first. None if there aren't two."""
    tr = sorted(shot_tracks(an, a, b), key=lambda t: -(t["talk"] + t["w"] * t["h"] * 5))[:2]
    if len(tr) < 2:
        return None
    W, H, bars = an["W"], an["H"], an["bars"]
    ar = 1080 / 960
    wins = []
    for t in sorted(tr, key=lambda t: t["cx"]):
        h = min(bars["h"], t["h"] * 3.0)
        w = h * H * ar / W
        if w > bars["w"]:
            w = bars["w"]
            h = w * W / ar / H
        x = min(max(t["cx"] - w / 2, bars["x"]), bars["x"] + bars["w"] - w)
        y = min(max(t["cy"] - h * 0.45, bars["y"]), bars["y"] + bars["h"] - h)
        wins.append([round(x, 4), round(y, 4), round(w, 4), round(h, 4)])
    return wins


def auto_mode(an: dict, a: float, b: float, cam: Optional[dict] = None) -> str:
    """Which layout Auto uses for the shot [a, b]. `cam` is the webcam box, if there is one."""
    tr = shot_tracks(an, a, b)
    if cam and (not tr or any(cam["x"] <= t["cx"] <= cam["x"] + cam["w"] and cam["y"] <= t["cy"] <= cam["y"] + cam["h"]
                              for t in tr)):
        return "split"  # streamer webcam over gameplay
    cw, _ = crop_size(an)
    if len(tr) >= 2:
        two = sorted(tr, key=lambda t: -(t["talk"] + t["w"] * t["h"] * 5))[:2]
        total = sum(t["talk"] for t in two) or 1e-6
        apart = abs(two[0]["cx"] - two[1]["cx"]) > cw * 0.75
        both_talk = min(t["talk"] for t in two) / total > 0.2
        both_seen = min(t["seen"] for t in two) > 0.5
        if apart and both_talk and both_seen and min(t["h"] for t in two) > 0.08:
            return "duo"
    if tr:
        return "face"
    det = [d for i in _shot_samples(an, a, b) if i < len(an.get("detail") or []) for d in [an["detail"][i]]]
    if det and float(np.median([min(d) for d in det])) > 0.07:
        return "blur"  # detail everywhere (screen, UI, text): show the whole picture
    return "action"
