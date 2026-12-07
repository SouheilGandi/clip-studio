"""Files clips use: image overlays, music, sound effects, caption styles and fonts."""
from __future__ import annotations

import shutil
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse

from ... import styles
from ...finishing import VIDEO_TYPES
from ..context import IMAGE_TYPES, AppContext, guard
from ..models import MusicSource, AssetSource, AssetData


def register(app: FastAPI, ctx: AppContext) -> None:
    queue, home = ctx.queue, ctx.home

    @app.post("/assets")
    def add_asset(body: AssetSource):
        import hashlib
        src = Path(body.path.strip('"'))
        ext = src.suffix.lower()
        if not src.is_file() or ext not in IMAGE_TYPES and ext not in VIDEO_TYPES:
            raise HTTPException(400, "pick a PNG, JPG or WEBP image, or an MP4, MOV, WEBM or MKV video")
        queue.assets.mkdir(parents=True, exist_ok=True)
        h = hashlib.sha1()
        with src.open("rb") as f:   # videos can be large: hash in blocks
            for block in iter(lambda: f.read(1 << 20), b""):
                h.update(block)
        name = h.hexdigest()[:16] + ext
        if not (queue.assets / name).exists():
            shutil.copy2(src, queue.assets / name)
        return {"file": name}

    @app.post("/assets/data")
    def add_asset_data(body: AssetData):
        import base64
        import hashlib
        try:
            raw = base64.b64decode(body.png_base64.split(",")[-1], validate=True)
        except ValueError:
            raise HTTPException(400, "not a base64 image")
        if not raw.startswith(b"\x89PNG"):
            raise HTTPException(400, "send a PNG image")
        queue.assets.mkdir(parents=True, exist_ok=True)
        name = hashlib.sha1(raw).hexdigest()[:16] + ".png"
        if not (queue.assets / name).exists():
            (queue.assets / name).write_bytes(raw)
        return {"file": name}

    @app.get("/assets/{name}")
    def get_asset(name: str):
        p = queue.assets / Path(name).name
        if not p.is_file():
            raise HTTPException(404, "asset not found")
        return FileResponse(p, media_type=IMAGE_TYPES.get(p.suffix.lower()) or VIDEO_TYPES.get(p.suffix.lower(), "image/png"))

    @app.get("/music")
    def list_music():
        return queue.music_list()

    @app.post("/music")
    def add_music(body: MusicSource):
        return guard(queue.add_music, body.path)

    @app.get("/music/file/{name}")
    def music_file(name: str):
        from ...motion import MUSIC_TYPES
        p = guard(queue.music_file, name)
        return FileResponse(p, media_type=MUSIC_TYPES.get(p.suffix.lower(), "audio/mpeg"))

    @app.get("/sfx/{name}.wav")
    def sfx_file(name: str):
        return FileResponse(guard(queue.sfx_file, name), media_type="audio/wav")

    # styles + fonts (for the editor and its live preview)
    @app.get("/styles")
    def list_styles():
        return {"default": styles.DEFAULT_STYLE,
                "presets": [{"id": k, "label": v["label"], "style": styles.preset_style(k)}
                            for k, v in styles.PRESETS.items()]}

    @app.get("/fonts")
    def list_fonts():
        return styles.list_fonts(home)

    @app.get("/fonts/file/{name}")
    def font_file(name: str):
        p = styles.fonts_dir(home) / Path(name).name
        if not p.is_file() or p.suffix.lower() not in (".ttf", ".otf"):
            raise HTTPException(404, "font not found")
        return FileResponse(p, media_type="font/ttf" if p.suffix.lower() == ".ttf" else "font/otf")
