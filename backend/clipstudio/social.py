"""Posting through the platforms' official APIs, the way clipping websites do it.

- YouTube: YouTube Data API v3. You connect a channel once in your normal browser (Google
  OAuth for desktop apps, loopback redirect to this backend); uploads are resumable.
- Instagram: Instagram API with Instagram Login (Business / Creator accounts). You paste the
  access token Meta's developer dashboard generates for the account; the app keeps it fresh.
  Reels are uploaded straight from this computer (resumable upload), then published.

Only the standard library is used (urllib), so nothing new to install.
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable

GOOGLE_AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN = "https://oauth2.googleapis.com/token"
YT_API = "https://www.googleapis.com/youtube/v3"
YT_UPLOAD = "https://www.googleapis.com/upload/youtube/v3/videos"
YT_SCOPES = "https://www.googleapis.com/auth/youtube.upload https://www.googleapis.com/auth/youtube.readonly"

IG_VERSION = "v23.0"
IG_GRAPH = f"https://graph.instagram.com/{IG_VERSION}"   # tokens from "Instagram login" (start with IG)
FB_GRAPH = f"https://graph.facebook.com/{IG_VERSION}"    # Facebook / Unified login tokens (system user, EAA...)
IG_REFRESH = "https://graph.instagram.com/refresh_access_token"

CHUNK = 8 * 1024 * 1024
_sleep = time.sleep  # tests make waiting instant


class SocialError(RuntimeError):
    """A platform refused a request. The message is shown to the user."""


# ------------------------------------------------------------------ HTTP
def http(method: str, url: str, *, params: dict | None = None, data: bytes | None = None,
         form: dict | None = None, js: dict | None = None, headers: dict | None = None,
         timeout: float = 120) -> tuple[int, dict, bytes]:
    """One HTTP request. Returns (status, headers, body). Raises SocialError on network errors.
    Tests replace this function."""
    if params:
        url += ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
    h = dict(headers or {})
    if form is not None:
        data = urllib.parse.urlencode(form).encode()
        h.setdefault("Content-Type", "application/x-www-form-urlencoded")
    elif js is not None:
        data = json.dumps(js).encode()
        h.setdefault("Content-Type", "application/json; charset=UTF-8")
    req = urllib.request.Request(url, data=data, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read()
    except urllib.error.HTTPError as e:
        return e.code, {k.lower(): v for k, v in (e.headers or {}).items()}, e.read() or b""
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise SocialError(f"no connection: {getattr(e, 'reason', e)}")


def _json(body: bytes) -> dict:
    try:
        d = json.loads(body or b"{}")
        return d if isinstance(d, dict) else {"data": d}
    except ValueError:
        return {"raw": body[:300].decode("utf-8", "replace")}


def _error_text(status: int, body: bytes) -> str:
    d = _json(body)
    err = d.get("error")
    if isinstance(err, dict):
        msg = err.get("message") or err.get("error_user_msg") or json.dumps(err)[:300]
        reasons = [x.get("reason") for x in err.get("errors", []) if isinstance(x, dict) and x.get("reason")]
        return f"{msg}" + (f" ({', '.join(reasons)})" if reasons else "")
    if isinstance(err, str):
        return d.get("error_description") or err
    return d.get("raw") or f"HTTP {status}"


def _ok(status: int, body: bytes, what: str) -> dict:
    if status >= 300:
        raise SocialError(f"{what}: {_error_text(status, body)}")
    return _json(body)


# ------------------------------------------------------------------ YouTube
def pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)[:96]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def youtube_auth_url(client_id: str, redirect_uri: str, state: str, challenge: str) -> str:
    return GOOGLE_AUTH + "?" + urllib.parse.urlencode({
        "client_id": client_id, "redirect_uri": redirect_uri, "response_type": "code",
        "scope": YT_SCOPES, "access_type": "offline", "prompt": "consent select_account",
        "include_granted_scopes": "true", "state": state,
        "code_challenge": challenge, "code_challenge_method": "S256"})


def youtube_exchange(client_id: str, client_secret: str, code: str, verifier: str, redirect_uri: str) -> dict:
    st, _h, body = http("POST", GOOGLE_TOKEN, form={
        "client_id": client_id, "client_secret": client_secret, "code": code, "code_verifier": verifier,
        "redirect_uri": redirect_uri, "grant_type": "authorization_code"})
    t = _ok(st, body, "Google sign-in")
    if not t.get("refresh_token"):
        raise SocialError("Google sent no refresh token. Remove Clip Studio from your Google account's "
                          "third-party access and connect again.")
    return {"access_token": t["access_token"], "refresh_token": t["refresh_token"],
            "expires_at": time.time() + float(t.get("expires_in", 3600)) - 60}


def youtube_token(auth: dict, client_id: str, client_secret: str, save: Callable[[dict], None]) -> str:
    """A valid access token, refreshed (and saved) when it expired."""
    if auth.get("access_token") and auth.get("expires_at", 0) > time.time():
        return auth["access_token"]
    st, _h, body = http("POST", GOOGLE_TOKEN, form={
        "client_id": client_id, "client_secret": client_secret,
        "refresh_token": auth.get("refresh_token", ""), "grant_type": "refresh_token"})
    if st >= 300:
        raise SocialError("YouTube connection expired, connect the account again "
                          f"({_error_text(st, body)})")
    t = _json(body)
    auth = {**auth, "access_token": t["access_token"], "expires_at": time.time() + float(t.get("expires_in", 3600)) - 60}
    save(auth)
    return auth["access_token"]


def youtube_channel(token: str) -> dict:
    st, _h, body = http("GET", f"{YT_API}/channels", params={"part": "snippet", "mine": "true"},
                        headers={"Authorization": f"Bearer {token}"})
    items = _ok(st, body, "YouTube channel").get("items") or []
    if not items:
        raise SocialError("this Google account has no YouTube channel")
    sn = items[0].get("snippet") or {}
    return {"channel_id": items[0]["id"], "channel_title": sn.get("title") or "",
            "handle": sn.get("customUrl") or ""}


def youtube_upload(token: str, file: Path, title: str, description: str,
                   progress: Callable[[float], None] = lambda f: None) -> dict:
    """Resumable upload of a public Short. Returns {"id", "url"}."""
    size = file.stat().st_size
    meta = {"snippet": {"title": (title or file.stem)[:100], "description": description[:4900], "categoryId": "24"},
            "status": {"privacyStatus": "public", "selfDeclaredMadeForKids": False, "embeddable": True}}
    st, h, body = http("POST", YT_UPLOAD, params={"uploadType": "resumable", "part": "snippet,status"}, js=meta,
                       headers={"Authorization": f"Bearer {token}", "X-Upload-Content-Type": "video/mp4",
                                "X-Upload-Content-Length": str(size)})
    _ok(st, body, "YouTube upload")
    session = h.get("location")
    if not session:
        raise SocialError("YouTube upload: no upload address returned")
    sent = 0
    with open(file, "rb") as f:
        while True:
            chunk = f.read(CHUNK)
            end = sent + len(chunk) - 1
            st, h, body = http("PUT", session, data=chunk, timeout=600, headers={
                "Authorization": f"Bearer {token}", "Content-Length": str(len(chunk)),
                "Content-Range": f"bytes {sent}-{end}/{size}"})
            if st in (200, 201):
                vid = _json(body).get("id")
                if not vid:
                    raise SocialError("YouTube upload finished without a video id")
                progress(1.0)
                return {"id": vid, "url": f"https://youtube.com/shorts/{vid}"}
            if st != 308:
                raise SocialError(f"YouTube upload: {_error_text(st, body)}")
            rng = h.get("range")  # "bytes=0-12345": what YouTube has so far
            sent = int(rng.split("-")[-1]) + 1 if rng else sent + len(chunk)
            f.seek(sent)
            progress(sent / size)
            if not chunk:
                raise SocialError("YouTube upload stopped before the end of the file")


# ------------------------------------------------------------------ Instagram
def graph_for(token: str) -> str:
    """Which Meta address a token belongs to: Instagram-login tokens start with "IG",
    Facebook / Unified login tokens (e.g. system user tokens) don't."""
    return IG_GRAPH if token.strip().upper().startswith("IG") else FB_GRAPH


def clean_token(raw: str) -> str:
    """A token as pasted: drop spaces / line breaks / quotes picked up while copying, and
    take it out of a pasted URL or "access_token=..." / "Bearer ..." text."""
    t = (raw or "").strip().strip('"\'')
    m = re.search(r"access_token=([^&#\s]+)", t)
    if m:
        t = urllib.parse.unquote(m.group(1))
    t = re.sub(r"^(bearer|oauth)\s+", "", t, flags=re.I)
    return re.sub(r"\s+", "", t).strip('"\'')


def _code(body: bytes) -> str:
    """" (190)" when Meta says the text isn't a valid token (OAuthException 190)."""
    err = _json(body).get("error") if body else None
    return " (190)" if isinstance(err, dict) and err.get("code") == 190 else ""


def _other(graph: str) -> str:
    return FB_GRAPH if graph == IG_GRAPH else IG_GRAPH


def instagram_me(token: str) -> dict:
    """The account an Instagram-login token belongs to."""
    st, _h, body = http("GET", f"{IG_GRAPH}/me", params={"fields": "user_id,username,account_type", "access_token": token})
    d = _ok(st, body, "Instagram account")
    uid = d.get("user_id") or d.get("id")
    if not uid:
        raise SocialError("Instagram did not say which account this token belongs to")
    return {"ig_user_id": str(uid), "username": d.get("username") or "", "account_type": d.get("account_type") or ""}


def instagram_accounts(token: str) -> list[dict]:
    """Every Instagram professional account a token can post to: [{ig_user_id, username, graph}].
    One Facebook / Unified login token (system user) can cover several accounts. Tries the
    address the token's prefix points to, then the other one (Meta's prefixes vary)."""
    first = graph_for(token)
    try:
        found = _accounts_on(first, token)
        if found or first == FB_GRAPH:
            return found
    except SocialError as e:
        err = e
    else:
        err = None
    try:
        return _accounts_on(_other(first), token)
    except SocialError:
        if err:
            raise err
        return []


def _accounts_on(graph: str, token: str) -> list[dict]:
    if graph == IG_GRAPH:
        return [{**instagram_me(token), "graph": IG_GRAPH}]
    found: dict[str, dict] = {}
    errors = []

    def add(items) -> None:
        for x in items or []:
            if isinstance(x, dict) and x.get("id"):
                found.setdefault(str(x["id"]), {"ig_user_id": str(x["id"]), "username": x.get("username") or "", "graph": FB_GRAPH})

    ig = "{id,username}"
    # accounts linked to Facebook Pages the token manages
    st, _h, body = http("GET", f"{FB_GRAPH}/me/accounts", params={
        "fields": f"instagram_business_account{ig}", "limit": "100", "access_token": token})
    if st < 300:
        add([p.get("instagram_business_account") for p in _json(body).get("data", [])])
    else:
        errors.append(_error_text(st, body) + _code(body))
    # accounts owned by / shared with the business portfolio (system users, Unified login)
    st, _h, body = http("GET", f"{FB_GRAPH}/me/businesses", params={
        "fields": f"instagram_business_accounts{ig},owned_instagram_accounts{ig}", "limit": "50", "access_token": token})
    if st < 300:
        for b in _json(body).get("data", []):
            for edge in ("instagram_business_accounts", "owned_instagram_accounts"):
                add((b.get(edge) or {}).get("data"))
    else:
        errors.append(_error_text(st, body) + _code(body))
    if not found and errors and len(errors) == 2 and all("token" in e.lower() or "(190)" in e for e in errors):
        raise SocialError(errors[0])
    if found:
        return list(found.values())
    # Unified login user tokens may lack pages_show_list / business_management: the Instagram
    # accounts they were granted are listed in the token's own scopes (debug_token target_ids)
    st, _h, body = http("GET", f"{FB_GRAPH}/debug_token", params={"input_token": token, "access_token": token})
    if st < 300:
        ids: list[str] = []
        for sc in (_json(body).get("data") or {}).get("granular_scopes") or []:
            if str(sc.get("scope", "")).startswith("instagram_"):
                ids += [str(t) for t in sc.get("target_ids") or [] if str(t) not in ids]
        for i in ids:
            st2, _h2, b2 = http("GET", f"{FB_GRAPH}/{i}", params={"fields": "id,username", "access_token": token})
            d = _json(b2) if st2 < 300 else {}
            if d.get("username"):
                found.setdefault(i, {"ig_user_id": i, "username": d["username"], "graph": FB_GRAPH})
        if found:
            return list(found.values())
    # Instagram user tokens from Unified login answer /me with the Instagram account itself
    st, _h, body = http("GET", f"{FB_GRAPH}/me", params={"fields": "id,username,name", "access_token": token})
    me = _json(body) if st < 300 else {}
    if me.get("username") and me.get("id"):
        return [{"ig_user_id": str(me["id"]), "username": me["username"], "graph": FB_GRAPH}]
    who = me.get("name") or me.get("id")
    raise SocialError("the token works, but it can't reach any Instagram account"
                      + (f" (Meta says it belongs to \"{who}\", not to an Instagram account)" if who else ""))


def instagram_account(token: str, ig_user_id: str) -> dict:
    """Check that a token can reach one Instagram account (by its id)."""
    first = graph_for(token)
    for g in (first, _other(first)):
        st, _h, body = http("GET", f"{g}/{ig_user_id}", params={"fields": "id,username", "access_token": token})
        if st < 300:
            d = _json(body)
            return {"ig_user_id": str(d.get("id") or ig_user_id), "username": d.get("username") or "", "graph": g}
        if g == first:
            err = _error_text(st, body)
    raise SocialError(f"Instagram account: {err}")


def instagram_refresh(auth: dict, save: Callable[[dict], None]) -> str:
    """Long-lived tokens last 60 days; refresh about every 20 days so they never run out.
    System user tokens (Facebook / Unified login) never expire: nothing to do."""
    tok = auth.get("access_token", "")
    if (auth.get("graph") or graph_for(tok)) != IG_GRAPH:
        return tok
    if time.time() - float(auth.get("refreshed_at") or 0) < 20 * 86400:
        return tok
    st, _h, body = http("GET", IG_REFRESH, params={"grant_type": "ig_refresh_token", "access_token": tok})
    if st < 300 and _json(body).get("access_token"):
        auth = {**auth, "access_token": _json(body)["access_token"], "refreshed_at": time.time()}
        save(auth)
        return auth["access_token"]
    if time.time() - float(auth.get("refreshed_at") or 0) > 58 * 86400:
        raise SocialError("Instagram token expired, paste a new one for this account")
    return tok  # e.g. token less than a day old: still fine


def instagram_reel(token: str, ig_user_id: str, file: Path, caption: str,
                   progress: Callable[[float], None] = lambda f: None,
                   sleep: Callable[[float], None] | None = None, wait_s: float = 600,
                   graph: str | None = None) -> dict:
    """Upload a Reel from this computer and publish it. Returns {"id", "url"}."""
    G = graph or graph_for(token)
    st, _h, body = http("POST", f"{G}/{ig_user_id}/media", form={
        "media_type": "REELS", "upload_type": "resumable", "caption": caption[:2200],
        "share_to_feed": "true", "access_token": token})
    d = _ok(st, body, "Instagram")
    container, uri = d.get("id"), d.get("uri")
    if not container:
        raise SocialError("Instagram did not create the post")
    uri = uri or f"https://rupload.facebook.com/ig-api-upload/{IG_VERSION}/{container}"
    data = file.read_bytes()
    st, _h, body = http("POST", uri, data=data, timeout=900, headers={
        "Authorization": f"OAuth {token}", "offset": "0", "file_size": str(len(data)),
        "Content-Type": "application/octet-stream"})
    _ok(st, body, "Instagram video upload")
    progress(0.6)
    # Instagram processes the video before it can be published
    deadline = time.time() + wait_s
    while True:
        st, _h, body = http("GET", f"{G}/{container}", params={"fields": "status_code,status", "access_token": token})
        s = _ok(st, body, "Instagram")
        code = s.get("status_code")
        if code in ("FINISHED", "PUBLISHED"):
            break
        if code in ("ERROR", "EXPIRED"):
            raise SocialError(f"Instagram could not process the video: {s.get('status') or code}")
        if time.time() > deadline:
            raise SocialError("Instagram took too long to process the video, try again later")
        (sleep or _sleep)(5)
    st, _h, body = http("POST", f"{G}/{ig_user_id}/media_publish", form={"creation_id": container, "access_token": token})
    media = _ok(st, body, "Instagram publish").get("id")
    url = ""
    if media:
        st, _h, body = http("GET", f"{G}/{media}", params={"fields": "permalink", "access_token": token})
        url = _json(body).get("permalink", "") if st < 300 else ""
    progress(1.0)
    return {"id": media or "", "url": url}
