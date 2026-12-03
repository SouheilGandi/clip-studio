import json
import time
import urllib.parse

from fastapi.testclient import TestClient

from clipstudio import api, social


class FakeNet:
    """Stands in for the platforms: records requests, answers like YouTube / Instagram."""

    def __init__(self):
        self.calls = []
        self.uploaded = b""
        self.ig_polls = 0

    def __call__(self, method, url, *, params=None, data=None, form=None, js=None, headers=None, timeout=120):
        self.calls.append((method, url, params, form, js, headers))
        ok = lambda d, h=None: (200, h or {}, json.dumps(d).encode())  # noqa: E731
        if url == social.GOOGLE_TOKEN:
            if form["grant_type"] == "authorization_code":
                assert form["code"] == "CODE" and form["code_verifier"]
                return ok({"access_token": "AT", "refresh_token": "RT", "expires_in": 3600})
            return ok({"access_token": "AT2", "expires_in": 3600})
        if url.endswith("/channels"):
            return ok({"items": [{"id": "UC1", "snippet": {"title": "Clip Circuit TV", "customUrl": "@clip.circuit-tv"}}]})
        if url == social.YT_UPLOAD:
            assert js["status"]["privacyStatus"] == "public"
            return 200, {"location": "https://upload.example/session1"}, b""
        if url == "https://upload.example/session1":
            self.uploaded += data
            total = int(headers["Content-Range"].split("/")[-1])
            if len(self.uploaded) < total:
                return 308, {"range": f"bytes=0-{len(self.uploaded) - 1}"}, b""
            return ok({"id": "vid123"})
        if url.startswith(social.FB_GRAPH) and str((params or {}).get("access_token", "")).startswith("That"):
            return 400, {}, json.dumps({"error": {"message": "Expected 1 '.' in the input", "code": 190}}).encode()
        if url.startswith(social.IG_GRAPH) and str((params or {}).get("access_token", "")).startswith("That"):
            return 400, {}, json.dumps({"error": {"message": "Cannot parse access token", "code": 190}}).encode()
        if url.endswith(("/me/accounts", "/me/businesses")) and params["access_token"] == "IGbad-tokenxxxxxxxxxxxxxx":
            return 400, {}, json.dumps({"error": {"message": "Invalid OAuth access token"}}).encode()
        if url.endswith(("/me/accounts", "/me/businesses")) and params["access_token"].startswith(("EAAunified", "EAAempty", "EAAscoped")):
            return ok({"data": []})
        if url.endswith("/me/accounts"):
            assert url.startswith(social.FB_GRAPH)
            return ok({"data": [{"id": "page1"}]})  # a Page without Instagram
        if url.endswith("/me/businesses"):
            return ok({"data": [{"id": "biz", "instagram_business_accounts": {"data": [
                {"id": "1789", "username": "clipcircuittv"}, {"id": "2000", "username": "clutchmoments2026"}]}}]})
        if url == f"{social.FB_GRAPH}/debug_token":
            if params["input_token"].startswith("EAAscoped"):
                return ok({"data": {"granular_scopes": [
                    {"scope": "instagram_basic", "target_ids": ["1789", "2000"]},
                    {"scope": "instagram_content_publish", "target_ids": ["1789"]},
                    {"scope": "ads_read"}]}})
            return ok({"data": {"granular_scopes": []}})
        if url == f"{social.FB_GRAPH}/1789":
            return ok({"id": "1789", "username": "clipcircuittv"})
        if url == f"{social.FB_GRAPH}/2000":
            return ok({"id": "2000", "username": "clutchmoments2026"})
        if url == f"{social.FB_GRAPH}/me":
            if params["access_token"].startswith("EAAunified"):
                return ok({"id": "2000", "username": "clutchmoments2026"})
            return ok({"id": "99", "name": "Some Page"})
        if url.endswith("/me"):
            if params["access_token"] == "IGfb-only-tokenxxxxxxxxxx" or params["access_token"].startswith("EAA"):
                return 400, {}, json.dumps({"error": {"message": "Invalid OAuth access token - Cannot parse access token"}}).encode()
            if params["access_token"] == "IGbad-tokenxxxxxxxxxxxxxx":
                return 400, {}, json.dumps({"error": {"message": "Invalid OAuth access token"}}).encode()
            return ok({"user_id": "1789", "username": "clipcircuittv", "account_type": "BUSINESS"})
        if url.endswith("/1789/media"):
            assert form["media_type"] == "REELS" and form["upload_type"] == "resumable"
            return ok({"id": "C55", "uri": "https://rupload.facebook.com/ig-api-upload/v23.0/C55"})
        if url.startswith("https://rupload.facebook.com/"):
            assert headers["file_size"] == str(len(data)) and headers["Authorization"].startswith("OAuth ")
            return ok({"success": True})
        if url.endswith("/C55"):
            self.ig_polls += 1
            return ok({"status_code": "IN_PROGRESS" if self.ig_polls < 2 else "FINISHED"})
        if url.endswith("/1789/media_publish"):
            return ok({"id": "M77"})
        if url.endswith("/M77"):
            return ok({"permalink": "https://www.instagram.com/reel/DAbc123/"})
        raise AssertionError(f"unexpected request {method} {url}")


def test_youtube_upload_resumes_in_chunks(tmp_path, monkeypatch):
    net = FakeNet()
    monkeypatch.setattr(social, "http", net)
    monkeypatch.setattr(social, "CHUNK", 4)
    f = tmp_path / "c.mp4"
    f.write_bytes(b"0123456789")
    r = social.youtube_upload("AT", f, "Title", "Desc #shorts")
    assert r == {"id": "vid123", "url": "https://youtube.com/shorts/vid123"} and net.uploaded == b"0123456789"


def test_instagram_reel_upload_and_publish(tmp_path, monkeypatch):
    net = FakeNet()
    monkeypatch.setattr(social, "http", net)
    f = tmp_path / "c.mp4"
    f.write_bytes(b"video")
    r = social.instagram_reel("TOK", "1789", f, "caption #tag", sleep=lambda s: None)
    assert r == {"id": "M77", "url": "https://www.instagram.com/reel/DAbc123/"} and net.ig_polls == 2


def _wait_post(client, pid, timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        p = next(x for x in client.get("/posts").json() if x["id"] == pid)
        if p["status"] in ("posted", "failed"):
            return p
        time.sleep(0.05)
    raise AssertionError("post stuck")


def test_connect_accounts_and_post_by_api(tmp_path, monkeypatch):
    net = FakeNet()
    monkeypatch.setattr(social, "http", net)
    app = api.create_app(home=tmp_path / "home", start_queue=False)
    db = app.state.db
    with TestClient(app) as client:
        jid = db.add_job("x.mp4", {})
        cid = db.replace_clips(jid, [{"start": 0, "end": 5, "title": "Hook"}])[0]
        clip = tmp_path / "clip.mp4"
        clip.write_bytes(b"videobytes")
        db.update_clip(cid, path=str(clip), status="approved",
                       post={"tiktok": "tt", "instagram": "ig caption", "youtube_title": "YT title", "youtube": "desc"})

        # YouTube: needs the Google client first, then sign-in in the browser
        yt = client.post("/accounts", json={"platform": "youtube", "name": "yt"}).json()
        assert yt["connected"] is False and yt["api_available"] and "auth" not in yt
        assert client.get("/oauth/youtube/start", params={"account_id": yt["id"]}).status_code == 409
        client.put("/settings", json={"youtube_client_id": "cid.apps.googleusercontent.com", "youtube_client_secret": "sec"})
        url = client.get("/oauth/youtube/start", params={"account_id": yt["id"]}).json()["url"]
        q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        assert q["redirect_uri"][0].endswith("/oauth/youtube/callback") and q["code_challenge_method"] == ["S256"]
        page = client.get("/oauth/youtube/callback", params={"state": q["state"][0], "code": "CODE"})
        assert page.status_code == 200 and "Clip Circuit TV" in page.text
        assert client.get("/oauth/youtube/callback", params={"state": q["state"][0], "code": "CODE"}).status_code == 400
        yt = next(a for a in client.get("/accounts").json() if a["id"] == yt["id"])
        assert yt["connected"] and yt["mode"] == "api" and yt["name"] == "@clip.circuit-tv" and "auth" not in yt
        assert client.get("/settings").json()["youtube_client_secret"].startswith("•")

        # Instagram: paste the token from Meta's dashboard
        ig = client.post("/accounts", json={"platform": "instagram", "name": "ig"}).json()
        bad = client.post(f"/accounts/{ig['id']}/instagram-token", json={"token": "IGbad-tokenxxxxxxxxxxxxxx"})
        assert bad.status_code == 400 and "Invalid OAuth" in bad.json()["detail"]
        ig = client.post(f"/accounts/{ig['id']}/instagram-token", json={"token": "IGgood-tokenxxxxxxxxxxxxx"}).json()
        assert ig["connected"] and ig["name"] == "@clipcircuittv"
        tt = client.post("/accounts", json={"platform": "tiktok", "name": "@tt"}).json()
        assert tt["connected"] is False and not tt["api_available"]

        # Post now: YouTube + Instagram go out by themselves, TikTok waits for the posting window
        monkeypatch.setattr(social, "_sleep", lambda s: None)
        made = client.post("/posts", json={"clip_ids": [cid], "account_ids": [yt["id"], ig["id"], tt["id"]], "now": True}).json()
        by = {p["platform"]: p for p in made}
        assert by["youtube"]["auto"] and by["instagram"]["auto"] and not by["tiktok"]["auto"]
        y = _wait_post(client, by["youtube"]["id"])
        i = _wait_post(client, by["instagram"]["id"])
        assert y["status"] == "posted" and y["url"] == "https://youtube.com/shorts/vid123"
        assert i["status"] == "posted" and i["url"] == "https://www.instagram.com/reel/DAbc123"
        meta = next(c[4] for c in net.calls if c[1] == social.YT_UPLOAD)
        assert meta["snippet"]["title"] == "YT title" and "#shorts" in meta["snippet"]["description"]
        # only the TikTok one needs you
        assert [p["id"] for p in client.get("/posts/due").json()] == [by["tiktok"]["id"]]
        assert {p["id"] for p in client.get("/posts/updates", params={"since": 0}).json()} == {y["id"], i["id"]}


def test_failed_post_shows_error_and_retries(tmp_path, monkeypatch):
    net = FakeNet()
    monkeypatch.setattr(social, "http", net)
    app = api.create_app(home=tmp_path / "home", start_queue=False)
    db = app.state.db
    with TestClient(app) as client:
        jid = db.add_job("x.mp4", {})
        cid = db.replace_clips(jid, [{"start": 0, "end": 5, "title": "Hook"}])[0]
        db.update_clip(cid, path=str(tmp_path / "missing.mp4"), status="approved")
        ig = client.post("/accounts", json={"platform": "instagram", "name": "ig"}).json()
        client.post(f"/accounts/{ig['id']}/instagram-token", json={"token": "IGgood-tokenxxxxxxxxxxxxx"})
        (tmp_path / "missing.mp4").write_bytes(b"v")
        made = client.post("/posts", json={"clip_ids": [cid], "account_ids": [ig["id"]]}).json()[0]
        (tmp_path / "missing.mp4").unlink()
        app.state.db.update_post(made["id"], due_at=time.time() - 5)
        app.state.publisher.run_due()
        p = _wait_post(client, made["id"])
        assert p["status"] == "failed" and "missing" in p["error"]
        (tmp_path / "missing.mp4").write_bytes(b"v")
        monkeypatch.setattr(social, "_sleep", lambda s: None)
        client.post(f"/posts/{made['id']}/publish")
        assert _wait_post(client, made["id"])["status"] == "posted"


def test_system_user_token_connects_every_account(tmp_path, monkeypatch):
    """Unified login (system user token, never expires) covers several accounts and posts via graph.facebook.com."""
    net = FakeNet()
    monkeypatch.setattr(social, "http", net)
    monkeypatch.setattr(social, "_sleep", lambda s: None)
    assert social.graph_for("IGAAxyz") == social.IG_GRAPH and social.graph_for("EAAxyz") == social.FB_GRAPH
    app = api.create_app(home=tmp_path / "home", start_queue=False)
    db = app.state.db
    with TestClient(app) as client:
        ig = client.post("/accounts", json={"platform": "instagram", "name": "@clutchmoments2026"}).json()
        r = client.post(f"/accounts/{ig['id']}/instagram-token", json={"token": "EAAsystemusertoken123456"}).json()
        assert r["connected"] and r["name"] == "@clutchmoments2026" and r["connected_count"] == 2
        accs = {a["name"]: a for a in client.get("/accounts").json()}
        assert set(accs) == {"@clutchmoments2026", "@clipcircuittv"} and all(a["connected"] for a in accs.values())
        # never refreshed (system user tokens don't expire)
        assert social.instagram_refresh({"access_token": "EAAx", "refreshed_at": 0}, lambda a: 1 / 0) == "EAAx"
        jid = db.add_job("x.mp4", {})
        cid = db.replace_clips(jid, [{"start": 0, "end": 5, "title": "Hook"}])[0]
        (tmp_path / "c.mp4").write_bytes(b"v")
        db.update_clip(cid, path=str(tmp_path / "c.mp4"), status="approved", post={"instagram": "cap"})
        p = client.post("/posts", json={"clip_ids": [cid], "account_ids": [accs["@clipcircuittv"]["id"]], "now": True}).json()[0]
        assert _wait_post(client, p["id"])["status"] == "posted"
        assert any(c[1] == f"{social.FB_GRAPH}/1789/media" for c in net.calls)


def test_pasted_token_is_cleaned_and_either_meta_address_works(tmp_path, monkeypatch):
    """Tokens copied with line breaks / quotes / inside a URL still work, and a token whose
    prefix points to the wrong Meta address falls back to the other one."""
    assert social.clean_token(' "IGAAab\ncd ef" ') == "IGAAabcdef"
    assert social.clean_token("https://x.com/cb#access_token=EAAxy%3Dz&expires_in=0") == "EAAxy=z"
    assert social.clean_token("Bearer EAAtok") == "EAAtok"
    net = FakeNet()
    monkeypatch.setattr(social, "http", net)
    monkeypatch.setattr(social, "_sleep", lambda s: None)
    app = api.create_app(home=tmp_path / "home", start_queue=False)
    db = app.state.db
    with TestClient(app) as client:
        ig = client.post("/accounts", json={"platform": "instagram", "name": "ig"}).json()
        bad = client.post(f"/accounts/{ig['id']}/instagram-token", json={"token": "IGbad-tokenxxxxxxxxxxxxxx"})
        assert bad.status_code == 400
        r = client.post(f"/accounts/{ig['id']}/instagram-token", json={"token": " IGfb-only-token\nxxxxxxxxxx "}).json()
        assert r["connected"] and r["connected_count"] == 2
        acc = next(a for a in db.accounts() if a["id"] == ig["id"])
        assert acc["auth"]["graph"] == social.FB_GRAPH and acc["auth"]["access_token"] == "IGfb-only-tokenxxxxxxxxxx"
        jid = db.add_job("x.mp4", {})
        cid = db.replace_clips(jid, [{"start": 0, "end": 5, "title": "Hook"}])[0]
        (tmp_path / "c.mp4").write_bytes(b"v")
        db.update_clip(cid, path=str(tmp_path / "c.mp4"), status="approved", post={"instagram": "cap"})
        p = client.post("/posts", json={"clip_ids": [cid], "account_ids": [ig["id"]], "now": True}).json()[0]
        assert _wait_post(client, p["id"])["status"] == "posted"
        assert any(c[1].startswith(social.FB_GRAPH) and c[1].endswith("/media") for c in net.calls)


def test_unified_instagram_user_token(tmp_path, monkeypatch):
    """A token for the Instagram user itself (no Pages / portfolio) is found through /me."""
    net = FakeNet()
    monkeypatch.setattr(social, "http", net)
    assert social.instagram_accounts("EAAunifiedtokenxxxxxxxxxx") == [
        {"ig_user_id": "2000", "username": "clutchmoments2026", "graph": social.FB_GRAPH}]
    try:
        social.instagram_accounts("EAAemptytokenxxxxxxxxxxxx")
        raise AssertionError("should fail")
    except social.SocialError as e:
        assert "Some Page" in str(e)


def test_text_that_is_not_a_token_is_called_invalid(monkeypatch):
    monkeypatch.setattr(social, "http", FakeNet())
    try:
        social.instagram_accounts("That token didn't work: something")
        raise AssertionError("should fail")
    except social.SocialError as e:
        assert "can't reach" not in str(e)


def test_token_without_page_permissions_finds_accounts_from_its_scopes(monkeypatch):
    """Unified login token with instagram_* granted but no pages_show_list: no Pages visible,
    the granted Instagram accounts come from debug_token's target_ids."""
    monkeypatch.setattr(social, "http", FakeNet())
    got = social.instagram_accounts("EAAscopedtokenxxxxxxxxxxx")
    assert {a["username"] for a in got} == {"clipcircuittv", "clutchmoments2026"}
    assert all(a["graph"] == social.FB_GRAPH for a in got)
