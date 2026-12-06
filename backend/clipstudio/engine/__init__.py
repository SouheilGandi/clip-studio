"""Media engine: download, transcribe, caption and render 9:16 clips.

Ported from the v1 clipper.py (clipping-workflow). Same behaviour, but as plain
functions with progress callbacks and cancel checks so the job queue can drive them.

The package is split by stage (one module each); every name is re-exported here so
`engine.render_clip`, `engine.transcribe`... keep working.
"""
from .. import reframe  # noqa: F401  (engine.reframe, used by callers)
from .proc import (  # noqa: F401
    own_group,
    OUT_W,
    OUT_H,
    Progress,
    Cancelled,
    _noop,
    have,
    slug,
    _live,
    _live_lock,
    _track,
    _untrack,
    kill_all,
    kill_tree,
    _run,
    probe_fps,
    parse_rate,
    probe_duration,
    has_audio,
)
from .picks import (  # noqa: F401
    to_sec,
    fmt_ts,
    parse_picks,
)
from .downloader import (  # noqa: F401
    download,
    _follow_download,
)
from .transcriber import (  # noqa: F401
    _add_nvidia_dlls,
    _transcribe_on,
    transcribe,
    transcript_lines,
)
from .layout import (  # noqa: F401
    RenderOptions,
    LAYOUT_MODES,
    SHOT_MODES,
    PIP_SHAPES,
    PIP_POS,
    BG_MODES,
    _unit,
    clean_layout,
    FIT_ZOOM,
    _even,
    _clamp,
    _sharpen,
    fill_window,
    _px,
    _follows,
    seg_chain,
    plan_shots,
    _out_segments,
    camera_commands,
)
from .overlays import (  # noqa: F401
    LOGO_MARGIN,
    logo_spec,
    image_specs,
    image_chain,
    progress_chain,
    hook_emoji_spec,
    with_watermark,
)
from .upscale import (  # noqa: F401
    UPSCALER_RELEASE,
    UPSCALER_ZIP,
    UPSCALE_MAX_H,
    upscaler_exe,
    upscale_video,
    upscale_frame,
)
from .render import (  # noqa: F401
    nvenc_available,
    video_encoder,
    blank_analysis,
    _filter_path,
    thumbnail,
    apply_cuts,
    _encode,
    render_clip,
    X_W,
    X_H,
    x_layout,
    render_x_clip,
)
