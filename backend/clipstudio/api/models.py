"""Request bodies of the HTTP API."""
from __future__ import annotations

from pydantic import BaseModel, Field


class ClipEdit(BaseModel):
    start: float | None = None
    end: float | None = None
    title: str | None = None
    style: dict | None = None        # this clip's own style (partial), see styles.py
    captions: list[dict] | None = None  # edited caption lines [{s, e, text}]
    reset_style: bool = False        # back to the campaign / app style
    reset_captions: bool = False     # back to automatic captions
    layout: dict | None = None       # engine.clean_layout: {mode, cam, split, frame, subject, bg, bg_color, seam}
    overlays: list[dict] | None = None  # [{file, x, y, w, opacity, s, e}]
    render: bool = False             # rebuild the video now (default: on export)
    edit: dict | None = None         # an edit's moments {kind?, parts: [{s, e, tr}]} (edits.py)


class ProblemReport(BaseModel):
    message: str = Field(max_length=2000)
    detail: str = Field(default="", max_length=20000)
    source: str = Field(default="window", max_length=40)


class PunchRequest(BaseModel):
    mode: str
    start: float | None = None
    end: float | None = None


class MusicSource(BaseModel):
    path: str


class UpscalePreview(BaseModel):
    t: float                         # source seconds
    win: list[float] = Field(default_factory=lambda: [0.0, 0.0, 1.0, 1.0])  # x, y, w, h fractions


class FramingRequest(BaseModel):
    subject: dict | None = None      # {t, x, y}: the person to follow, None = whoever talks


class CleanCaptions(BaseModel):
    captions: list[dict] | None = None  # the lines shown in the editor (default: saved ones)


class PostTexts(BaseModel):
    tiktok: str = ""
    instagram: str = ""
    youtube_title: str = ""
    youtube: str = ""
    x: str = ""
    sfw: bool | None = None          # the AI's safe-for-work call on the clip (None = not judged)
    sfw_reason: str = ""
    off: list[str] = Field(default_factory=list)    # platforms this clip does NOT go to
    allow: list[str] = Field(default_factory=list)  # strict platforms you allowed despite sfw = false
    alts: dict[str, list[str]] = Field(default_factory=dict)  # other versions of each text, to pick from


class KeyNames(BaseModel):
    names: list[str] = Field(default_factory=list)


class WritePosts(BaseModel):
    clip_ids: list[int] | None = None


class ExportReq(BaseModel):
    campaign_id: int | None = None   # all projects of a campaign
    job_id: int | None = None        # or one project
    write_posts: bool = True         # write missing post texts first
    clip_ids: list[int] | None = None  # only these clips (picked on the grid), approved or not


class AssetSource(BaseModel):
    path: str  # an image on this computer


class AssetData(BaseModel):
    png_base64: str = Field(max_length=4_000_000)  # an image made in the app (emoji sticker)


class NewClip(BaseModel):
    start: float
    end: float
    title: str = ""


class NewEdit(BaseModel):
    parts: list[dict] = Field(min_length=1)  # [{s, e, tr}] source seconds, in play order
    kind: str = "compilation"                # compilation | story
    title: str = ""


class DraftEdit(BaseModel):
    campaign_id: int | None = None
    theme: str = Field(default="", max_length=300)
    kind: str = "auto"                     # auto | compilation | story
    clip_ids: list[int] | None = None      # only from these clips (ticked in the grid)
    sources: list[str] = Field(default_factory=list)  # new links: processed first, then used


class PickMore(BaseModel):
    count: int = 3


class NewJobs(BaseModel):
    sources: list[str] = Field(min_length=1)
    options: dict = Field(default_factory=dict)  # per-job overrides: num_picks, language, render{...}
    campaign_id: int | None = None


class JobEdit(BaseModel):
    campaign_id: int | None = None  # None = move to "No campaign"


class NewCampaign(BaseModel):
    name: str = Field(min_length=1, max_length=120)


class CampaignPosting(BaseModel):
    account_ids: list[int] = Field(default_factory=list)  # pre-ticked when posting this campaign's clips
    slots: list[str] = Field(default_factory=list)        # own posting times, [] = the app's


class CampaignEdit(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    rules_text: str | None = None
    rules: dict | None = None
    posting: CampaignPosting | None = None


class NewAccount(BaseModel):
    platform: str
    name: str = Field(min_length=1, max_length=80)


class AccountEdit(BaseModel):
    name: str = Field(min_length=1, max_length=80)


class NewPosts(BaseModel):
    clip_ids: list[int] = Field(min_length=1)
    account_ids: list[int] = Field(min_length=1)
    now: bool = False                # post right away instead of the next free slots


class InstagramToken(BaseModel):
    token: str = Field(min_length=20, max_length=2000)  # from Meta's developer dashboard
    ig_user_id: str = ""             # which account, when the token covers several and can't tell


class PostEdit(BaseModel):
    status: str | None = None        # scheduled | posted | skipped
    url: str | None = None
    due_at: float | None = None


class RulesSource(BaseModel):
    text: str = ""
    pdf_path: str = ""  # a PDF on this computer (picked in the app)


class LogoSource(BaseModel):
    path: str  # an image on this computer (picked or dropped in the app)
