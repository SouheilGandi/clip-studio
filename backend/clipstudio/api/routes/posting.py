"""Social accounts (YouTube OAuth, Instagram token), the posting queue and assisted posting."""
from __future__ import annotations

import html
import secrets
import time

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse

from ... import posting, publish, social
from ...publisher import connected
from ..context import AppContext
from ..models import NewAccount, AccountEdit, NewPosts, InstagramToken, PostEdit

OAUTH_TTL_S = 15 * 60  # a Google sign-in started in the app must finish within this


def register(app: FastAPI, ctx: AppContext) -> None:
    db, settings, hub, publisher, oauth_pending, _prepare = ctx.db, ctx.settings, ctx.hub, ctx.publisher, ctx.oauth_pending, ctx.prepare

    # ------------------------------------------------------------- posting
    def _account_out(a: dict) -> dict:
        """Never sends tokens to the app."""
        out = {k: v for k, v in a.items() if k != "auth"}
        return {**out, "connected": connected(a), "mode": "api" if connected(a) else "window",
                "api_available": a["platform"] in ("youtube", "instagram"),
                "login_url": posting.LOGIN_URLS.get(a["platform"], ""),
                "upload_url": posting.UPLOAD_URLS.get(a["platform"], "")}

    def _post_out(p: dict | None) -> dict | None:
        if p is None:
            return None
        return {**p, "auto": connected(db.account(p["account_id"])) if p.get("account_id") else False}

    @app.get("/oauth/youtube/start")
    def youtube_start(account_id: int, request: Request):
        """Google sign-in for a YouTube account, opened in your normal browser."""
        acc = db.account(account_id)
        if not acc or acc["platform"] != "youtube":
            raise HTTPException(404, "YouTube account not found")
        s = settings.get()
        if not s.get("youtube_client_id") or not s.get("youtube_client_secret"):
            raise HTTPException(409, "Add your Google client ID and secret in Settings → Social accounts first")
        port = request.url.port or 8765
        redirect = f"http://127.0.0.1:{port}/oauth/youtube/callback"
        verifier, challenge = social.pkce_pair()
        state = secrets.token_urlsafe(24)
        now = time.time()
        for k in [k for k, v in oauth_pending.items() if now - v.get("t", 0) > OAUTH_TTL_S]:
            oauth_pending.pop(k, None)  # sign-ins started and never finished
        oauth_pending[state] = {"account_id": account_id, "verifier": verifier, "redirect": redirect, "t": now}
        return {"url": social.youtube_auth_url(s["youtube_client_id"], redirect, state, challenge)}

    def _page(title: str, text: str, ok: bool) -> HTMLResponse:
        color = "#22c55e" if ok else "#ef4444"
        return HTMLResponse(f"""<!doctype html><meta charset="utf-8"><title>{title}</title>
<body style="background:#0b0d12;color:#e8eaf0;font-family:Segoe UI,system-ui,sans-serif;display:grid;place-items:center;height:100vh;margin:0">
<div style="max-width:440px;text-align:center"><h2 style="color:{color}">{title}</h2><p>{text}</p></div></body>""",
                            status_code=200 if ok else 400)

    @app.get("/oauth/youtube/callback")
    def youtube_callback(state: str = "", code: str = "", error: str = ""):
        pend = oauth_pending.pop(state, None)
        if pend and time.time() - pend.get("t", 0) > OAUTH_TTL_S:
            pend = None  # an old sign-in link
        if error or not pend or not code:
            return _page("Not connected", f"Google said: {html.escape(error or 'the sign-in link expired')}. Close this tab and try again from Clip Studio.", False)
        s = settings.get()
        try:
            auth = social.youtube_exchange(s["youtube_client_id"], s["youtube_client_secret"], code,
                                           pend["verifier"], pend["redirect"])
            ch = social.youtube_channel(auth["access_token"])
        except social.SocialError as e:
            return _page("Not connected", html.escape(str(e)), False)
        db.set_account_auth(pend["account_id"], auth, ch)
        if ch.get("channel_title"):
            db.rename_account(pend["account_id"], ch["handle"] or ch["channel_title"])
        hub.publish({"type": "posts"})
        return _page("YouTube connected", f"Clip Studio can now post Shorts to <b>{html.escape(str(ch.get('channel_title') or ''))}</b>. You can close this tab.", True)

    @app.post("/accounts/{aid}/instagram-token")
    def instagram_token(aid: int, body: InstagramToken):
        """Connect Instagram with a token from Meta's dashboard. One system user token
        (Unified login) can cover several accounts: the others are added and connected too."""
        acc = db.account(aid)
        if not acc or acc["platform"] != "instagram":
            raise HTTPException(404, "Instagram account not found")
        tok = social.clean_token(body.token)
        try:
            if body.ig_user_id.strip():
                found = [social.instagram_account(tok, body.ig_user_id.strip())]
            else:
                found = social.instagram_accounts(tok)
        except social.SocialError as e:
            hint = (" The token looks cut off: on Meta's page use the copy button next to the token, "
                    "or generate a new one, then paste it again.") if "parse" in str(e).lower() else ""
            if "can't reach any instagram" in str(e).lower():
                hint = (" Meta doesn't say which Instagram account it is for: type the account's ID in the "
                        "'Instagram account ID' box (the number next to the account on Meta's 'Generate access tokens' step).")
            raise HTTPException(400, f"That token didn't work: {e}.{hint}")
        if not found:
            raise HTTPException(400, "The token works, but it can't reach any Instagram account. In the Meta "
                                     "configuration, add your Instagram accounts as assets, then generate the token again.")
        norm = lambda n: (n or "").lower().lstrip("@").strip()  # noqa: E731
        others = [a for a in db.accounts() if a["platform"] == "instagram" and a["id"] != aid]
        # this account: the found one with the same name, else the first one not used by another account
        taken = {(o.get("auth") or {}).get("ig_user_id") for o in others}
        mine = next((f for f in found if norm(f["username"]) == norm(acc["name"])), None) \
            or next((f for f in found if f["ig_user_id"] not in taken), found[0])
        now = time.time()

        def link(target_id: int, f: dict) -> None:
            db.set_account_auth(target_id, {"access_token": tok, "ig_user_id": f["ig_user_id"], "refreshed_at": now,
                                              "graph": f.get("graph") or social.graph_for(tok)},
                                {"username": f["username"], "ig_user_id": f["ig_user_id"]})
            if f.get("username"):
                db.rename_account(target_id, "@" + f["username"])
        link(aid, mine)
        for f in found:
            if f is mine:
                continue
            same = next((o for o in others if (o.get("auth") or {}).get("ig_user_id") == f["ig_user_id"]
                         or norm(o["name"]) == norm(f["username"])), None)
            link(same["id"] if same else db.add_account("instagram", "@" + (f["username"] or f["ig_user_id"])), f)
        hub.publish({"type": "posts"})
        return {**_account_out(db.account(aid)), "connected_count": len(found)}

    @app.post("/accounts/{aid}/disconnect")
    def disconnect_account(aid: int):
        if not db.account(aid):
            raise HTTPException(404, "account not found")
        db.set_account_auth(aid, None, None)
        hub.publish({"type": "posts"})
        return _account_out(db.account(aid))

    @app.get("/accounts")
    def list_accounts():
        return [_account_out(a) for a in db.accounts()]

    @app.post("/accounts")
    def add_account(body: NewAccount):
        if body.platform not in posting.PLATFORMS:
            raise HTTPException(400, "platform must be tiktok, instagram, youtube or x")
        aid = db.add_account(body.platform, body.name.strip())
        hub.publish({"type": "posts"})
        return _account_out(db.account(aid))

    @app.patch("/accounts/{aid}")
    def edit_account(aid: int, body: AccountEdit):
        if not db.account(aid):
            raise HTTPException(404, "account not found")
        db.rename_account(aid, body.name.strip())
        hub.publish({"type": "posts"})
        return _account_out(db.account(aid))

    @app.delete("/accounts/{aid}")
    def delete_account(aid: int):
        if not db.account(aid):
            raise HTTPException(404, "account not found")
        db.delete_account(aid)
        hub.publish({"type": "posts"})
        return {"ok": True}

    def _slots_for(clip_id: int) -> list[str]:
        c = db.clip(clip_id)
        job = db.job(c["job_id"]) if c else None
        camp = db.campaign(job["campaign_id"]) if job and job.get("campaign_id") else None
        own = (camp or {}).get("posting", {}).get("slots") or []
        return posting.clean_slots(own) or posting.clean_slots(settings.get().get("post_slots")) or posting.DEFAULT_SLOTS

    def _roll_missed() -> None:
        """Due posts nobody posted within 2 h move to the account's next free slot."""
        now = time.time()
        late = [p for p in db.posts(status="scheduled") if p["due_at"] < now - posting.MISSED_AFTER_S]
        for p in late:
            taken = {round(x["due_at"]) for x in db.posts(status="scheduled")
                     if x["account_id"] == p["account_id"] and x["id"] != p["id"]}
            db.update_post(p["id"], due_at=posting.next_slot(_slots_for(p["clip_id"]), now, taken))
        if late:
            hub.publish({"type": "posts"})

    @app.post("/posts")
    def add_posts(body: NewPosts):
        """Queue clips for accounts: each (clip, account) gets the account's next free slot,
        never the same slot as the clip on another account, so it goes out staggered.
        With `now`, they are due right away. A clip already queued or posted on an account
        is not added twice (with `now`, its queued post becomes due now)."""
        now = time.time()
        accounts = {a["id"]: a for a in db.accounts()}
        unknown = [a for a in body.account_ids if a not in accounts]
        if unknown:
            raise HTTPException(404, f"account(s) not found: {unknown}")
        out = []
        for cid in body.clip_ids:
            c = db.clip(cid)
            if not c:
                raise HTTPException(404, f"clip {cid} not found")
            if not c.get("path"):
                raise HTTPException(409, f"clip {cid} has no video yet")
            mine = db.posts(clip_id=cid)
            slots = _slots_for(cid)
            job = db.job(c["job_id"]) or {}
            camp = db.campaign(job["campaign_id"]) if job.get("campaign_id") else None
            allowed = publish.postable(c, camp["rules"] if camp else None)
            for aid in body.account_ids:
                if accounts[aid]["platform"] not in allowed:
                    continue  # the clip doesn't go there (unticked, or not safe for that platform)
                old = next((p for p in mine if p["account_id"] == aid and p["status"] in ("scheduled", "posted")), None)
                if old:
                    if body.now and old["status"] == "scheduled":
                        db.update_post(old["id"], due_at=now)
                        out.append(old["id"])
                    continue
                if body.now:
                    due = now
                else:
                    sched = db.posts(status="scheduled")
                    taken = {round(p["due_at"]) for p in sched if p["account_id"] == aid}
                    avoid = {round(p["due_at"]) for p in sched if p["clip_id"] == cid}
                    due = posting.next_slot(slots, now, taken, avoid)
                out.append(db.add_post(cid, accounts[aid], due))
        hub.publish({"type": "posts"})
        if body.now:  # accounts connected by API post by themselves right away
            for pid in out:
                if connected(accounts.get(db.post(pid)["account_id"])):
                    publisher.publish_async(pid)
        return [_post_out(db.post(p)) for p in out]

    @app.get("/posts")
    def list_posts(campaign_id: int | None = None, clip_id: int | None = None, status: str | None = None,
                   no_campaign: bool = False):
        _roll_missed()
        return [_post_out(p) for p in db.posts(campaign_id=campaign_id, clip_id=clip_id, status=status,
                                                 any_campaign=not no_campaign)]

    @app.get("/posts/due")
    def due_posts():
        """Queued posts whose time has come and that need you (posting window). Posts on
        accounts connected by API go out by themselves."""
        _roll_missed()
        now = time.time()
        return [_post_out(p) for p in db.posts(status="scheduled")
                if p["due_at"] <= now and not connected(db.account(p["account_id"]) if p["account_id"] else None)]

    @app.get("/posts/updates")
    def post_updates(since: float):
        """Automatic posts that finished (posted or failed) since a time, for desktop notifications."""
        return [_post_out(p) for p in db.posts() if p["status"] in ("posted", "failed")
                and (p.get("updated_at") or 0) > since and p.get("account_id")
                and connected(db.account(p["account_id"]))]

    @app.post("/posts/{pid}/publish")
    def publish_post(pid: int):
        """Post now through the API (also: retry a failed post)."""
        p = _post(pid)
        if p["status"] == "posted":
            raise HTTPException(409, "already posted")
        if not connected(db.account(p["account_id"]) if p["account_id"] else None):
            raise HTTPException(409, "this account isn't connected by API, use the posting window")
        if p["status"] == "failed":
            db.update_post(pid, status="scheduled", error=None)
        publisher.publish_async(pid)
        return _post_out(db.post(pid))

    def _post(pid: int) -> dict:
        p = db.post(pid)
        if not p:
            raise HTTPException(404, "post not found")
        return p

    @app.patch("/posts/{pid}")
    def edit_post(pid: int, body: PostEdit):
        p = _post(pid)
        fields: dict = {}
        if body.status is not None:
            if body.status not in ("scheduled", "posted", "skipped"):
                raise HTTPException(400, "status must be scheduled, posted or skipped")
            fields["status"] = body.status
            fields["posted_at"] = time.time() if body.status == "posted" else None
        if body.url is not None:
            url = body.url.strip()
            fields["url"] = posting.find_link(p["platform"], url) or url or None
        if body.due_at is not None:
            fields["due_at"] = float(body.due_at)
        if fields:
            db.update_post(pid, **fields)
        hub.publish({"type": "posts"})
        return _post_out(db.post(pid))

    @app.delete("/posts/{pid}")
    def delete_post(pid: int):
        _post(pid)
        db.delete_post(pid)
        hub.publish({"type": "posts"})
        return {"ok": True}

    @app.post("/posts/{pid}/prepare")
    def prepare_post(pid: int):
        """Everything the posting window needs: the up-to-date video file and the text to type."""
        p = _post(pid)
        try:
            prep = _prepare(pid)
        except ValueError as e:
            raise HTTPException(409, str(e))
        acc = db.account(p["account_id"]) if p.get("account_id") else None
        clip = prep["clip"]
        return {"post": p, "file": prep["file"], "caption": prep["caption"], "title": prep["title"],
                "note": posting.length_note(p["platform"], float(clip["end"]) - float(clip["start"])),
                "upload_url": posting.UPLOAD_URLS[p["platform"]],
                "link_pattern": posting.POST_LINK[p["platform"]].pattern,
                "account": _account_out(acc) if acc else None,
                "platform_name": posting.PLATFORM_NAMES[p["platform"]]}
