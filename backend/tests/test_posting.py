import time
from datetime import datetime

from fastapi.testclient import TestClient

from clipstudio import api, posting


def test_clean_slots_and_next_slot():
    assert posting.clean_slots(["19:00", "1:5", "bad", "25:00", "19:00"]) == ["01:05", "19:00"]
    after = datetime(2026, 12, 2, 15, 0).timestamp()
    slots = ["14:00", "19:00", "01:00"]
    t = posting.next_slot(slots, after, set())
    assert datetime.fromtimestamp(t) == datetime(2026, 12, 2, 19, 0)
    # 19:00 taken by this account -> 01:00 next day; also avoided by the same clip -> 14:00
    t2 = posting.next_slot(slots, after, {round(t)})
    assert datetime.fromtimestamp(t2) == datetime(2026, 12, 3, 1, 0)
    t3 = posting.next_slot(slots, after, {round(t)}, {round(t2)})
    assert datetime.fromtimestamp(t3) == datetime(2026, 12, 3, 14, 0)


def test_find_link_and_caption():
    assert posting.find_link("youtube", "see https://youtube.com/shorts/abcDEF123 ok") == "https://youtube.com/shorts/abcDEF123"
    assert posting.find_link("tiktok", "https://www.tiktok.com/@me.page/video/7312345678901234567?x=1") == \
        "https://www.tiktok.com/@me.page/video/7312345678901234567"
    assert posting.find_link("instagram", "https://www.instagram.com/reel/C1abc-_9/") == "https://www.instagram.com/reel/C1abc-_9"
    assert posting.find_link("tiktok", "https://youtube.com/shorts/abcdefg") is None
    post = {"tiktok": "tt #a", "instagram": "ig", "youtube_title": "T", "youtube": "D #shorts"}
    assert posting.caption_for("youtube", post) == {"title": "T", "caption": "D #shorts"}
    assert posting.caption_for("tiktok", None, "Hook") == {"title": "", "caption": "Hook"}


def _seed(client, tmp_path):
    """A campaign with one project and two rendered clips, straight in the database."""
    app = client.app
    db = app.state.db
    cid = client.post("/campaigns", json={"name": "Acme"}).json()["id"]
    jid = db.add_job("x.mp4", {}, cid)
    ids = db.replace_clips(jid, [{"start": 0, "end": 5, "title": "One"}, {"start": 6, "end": 9, "title": "Two"}])
    for i in ids:
        f = tmp_path / f"clip{i}.mp4"
        f.write_bytes(b"video")
        db.update_clip(i, path=str(f), status="approved",
                       post={"tiktok": "tt", "instagram": "ig", "youtube_title": "yt", "youtube": "desc"})
    return cid, jid, ids


def test_accounts_queue_and_links(tmp_path):
    app = api.create_app(home=tmp_path / "home", start_queue=False)
    with TestClient(app) as client:
        cid, jid, (c1, c2) = _seed(client, tmp_path)
        assert client.post("/accounts", json={"platform": "facebook", "name": "x"}).status_code == 400
        tt = client.post("/accounts", json={"platform": "tiktok", "name": "@tt"}).json()
        ig1 = client.post("/accounts", json={"platform": "instagram", "name": "@ig1"}).json()
        ig2 = client.post("/accounts", json={"platform": "instagram", "name": "@ig2"}).json()
        assert ig1["login_url"].startswith("https://www.instagram.com")

        # campaign defaults
        camp = client.patch(f"/campaigns/{cid}", json={"posting": {"account_ids": [tt["id"], ig1["id"]],
                                                                   "slots": ["9:00", "21:30"]}}).json()
        assert camp["posting"] == {"account_ids": [tt["id"], ig1["id"]], "slots": ["09:00", "21:30"]}

        # queue both clips on all three accounts
        made = client.post("/posts", json={"clip_ids": [c1, c2], "account_ids": [tt["id"], ig1["id"], ig2["id"]]}).json()
        assert len(made) == 6
        now = time.time()
        assert all(p["due_at"] > now and p["status"] == "scheduled" for p in made)
        assert all(datetime.fromtimestamp(p["due_at"]).strftime("%H:%M") in ("09:00", "21:30") for p in made)
        # one account never has two posts in the same slot
        for a in (tt, ig1, ig2):
            dues = [p["due_at"] for p in made if p["account_id"] == a["id"]]
            assert len(set(dues)) == len(dues)
        # one clip never goes out on two accounts in the same slot
        for c in (c1, c2):
            dues = [p["due_at"] for p in made if p["clip_id"] == c]
            assert len(set(dues)) == len(dues)
        # not added twice
        assert len(client.post("/posts", json={"clip_ids": [c1], "account_ids": [tt["id"]]}).json()) == 0
        assert len(client.get("/posts", params={"campaign_id": cid}).json()) == 6
        assert client.get("/posts/due").json() == []

        # post now: the queued post becomes due
        p = next(x for x in made if x["clip_id"] == c1 and x["account_id"] == tt["id"])
        assert client.post("/posts", json={"clip_ids": [c1], "account_ids": [tt["id"]], "now": True}).json()[0]["id"] == p["id"]
        due = client.get("/posts/due").json()
        assert [d["id"] for d in due] == [p["id"]]

        # what the posting window gets
        prep = client.post(f"/posts/{p['id']}/prepare").json()
        assert prep["caption"] == "tt" and prep["file"].endswith(f"clip{c1}.mp4")
        assert prep["upload_url"].startswith("https://www.tiktok.com") and prep["account"]["name"] == "@tt"
        yt = client.post("/accounts", json={"platform": "youtube", "name": "Chan"}).json()
        ypost = client.post("/posts", json={"clip_ids": [c2], "account_ids": [yt["id"]], "now": True}).json()[0]
        yprep = client.post(f"/posts/{ypost['id']}/prepare").json()
        assert yprep["title"] == "yt" and yprep["caption"] == "desc"

        # mark posted with a messy link: the clean post link is kept
        done = client.patch(f"/posts/{p['id']}", json={"status": "posted",
                                                       "url": "https://www.tiktok.com/@tt/video/123456?is_from=web"}).json()
        assert done["url"] == "https://www.tiktok.com/@tt/video/123456" and done["posted_at"]
        assert [d["id"] for d in client.get("/posts/due").json()] == [ypost["id"]]

        # removing an account drops its queued posts, keeps posted links
        client.delete(f"/accounts/{tt['id']}")
        left = client.get("/posts", params={"campaign_id": cid}).json()
        assert any(x["id"] == p["id"] and x["account_name"] == "@tt" for x in left)
        assert not any(x["account_id"] == tt["id"] and x["status"] == "scheduled" for x in left)


def test_missed_posts_move_to_next_slot(tmp_path):
    app = api.create_app(home=tmp_path / "home", start_queue=False)
    with TestClient(app) as client:
        _cid, _jid, (c1, _c2) = _seed(client, tmp_path)
        ig = client.post("/accounts", json={"platform": "instagram", "name": "@ig"}).json()
        p = client.post("/posts", json={"clip_ids": [c1], "account_ids": [ig["id"]], "now": True}).json()[0]
        app.state.db.update_post(p["id"], due_at=time.time() - 3 * 3600)
        rolled = client.get("/posts", params={"clip_id": c1}).json()[0]
        assert rolled["due_at"] > time.time() and rolled["status"] == "scheduled"


def test_x_platform():
    assert "x" in posting.PLATFORMS
    assert posting.find_link("x", "View https://x.com/clipcircuit/status/1865000000000000001 now") \
        == "https://x.com/clipcircuit/status/1865000000000000001"
    assert posting.find_link("x", "https://twitter.com/a_b/status/42?s=20") == "https://twitter.com/a_b/status/42"
    assert posting.find_link("x", "https://x.com/home") is None
    # its own text first, else the TikTok caption (clips written before X was added)
    assert posting.caption_for("x", {"x": "hi #a", "tiktok": "tt"})["caption"] == "hi #a"
    assert posting.caption_for("x", {"tiktok": "tt #b"}) == {"title": "", "caption": "tt #b"}
    long = " ".join(["word"] * 80) + " #tag"
    fit = posting.caption_for("x", {"x": long})["caption"]
    assert len(fit) <= 280 and long.startswith(fit)
    assert posting.length_note("x", 150) and not posting.length_note("x", 90)
    assert not posting.length_note("tiktok", 300)
