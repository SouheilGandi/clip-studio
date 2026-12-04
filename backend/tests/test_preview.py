import json
import subprocess

from clipstudio import preview


def _probe(p):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,height:format=duration",
                          "-of", "json", str(p)], capture_output=True, text=True).stdout
    return json.loads(out)


def test_span_pads_and_rounds():
    assert preview.span(65, 90, 3600) == (40, 110)
    assert preview.span(3, 20, 30) == (0, 30)


def test_preview_copy_is_small_reused_and_keeps_sound(tmp_path, sample_video):
    work = tmp_path / "w"
    work.mkdir()
    f, a, b = preview.make(work, sample_video, 2, 6, 12.0)
    assert (a, b) == (0, 12) and f.exists()
    info = _probe(f)
    kinds = {s["codec_type"]: s for s in info["streams"]}
    assert "audio" in kinds and kinds["video"]["height"] <= preview.MAX_H
    assert abs(float(info["format"]["duration"]) - 12) < 0.6
    # inside an existing copy: same file, no new encode
    f2, a2, b2 = preview.make(work, sample_video, 3, 5, 12.0)
    assert f2 == f and (a2, b2) == (a, b)


def test_preview_endpoint_serves_a_copy(tmp_path, sample_video):
    from fastapi.testclient import TestClient
    from clipstudio import api
    app = api.create_app(home=tmp_path / "home")
    work = tmp_path / "job"
    work.mkdir()
    (work / "source.mp4").write_bytes(sample_video.read_bytes())
    jid = app.state.db.add_job(str(sample_video), {})
    app.state.db.update_job(jid, workdir=str(work), duration=12.0, status="done")
    with TestClient(app) as client:
        r = client.get(f"/jobs/{jid}/preview", params={"start": 2, "end": 6}).json()
        assert r["from"] == 0 and r["url"].endswith(".mp4")
        v = client.get(r["url"])
        assert v.status_code == 200 and len(v.content) > 1000
        assert client.get(f"/jobs/{jid}/preview/..%2Fsource.mp4").status_code == 404
