"""Fast answers: gzip, "same as before" (304) for unchanged data, long-lived scripts."""

import gzip
import json
import re

import pytest

from app import Scanner, create_app
from mtgscanner import config
from test_scanner import db  # noqa: F401  (db is a fixture)

GZ = {"Accept-Encoding": "gzip, deflate"}


@pytest.fixture
def client(db, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "COLLECTION_CSV", tmp_path / "collection.csv")
    return create_app(Scanner(db, None, source=None)).test_client()


def test_pages_scripts_and_styles_are_gzipped(client):
    for path, kind in (("/collection", "text/html"), ("/static/app.js", "javascript"), ("/static/style.css", "text/css")):
        plain = client.get(path)
        assert "Content-Encoding" not in plain.headers, path            # only for browsers that ask
        res = client.get(path, headers=GZ)
        assert res.headers["Content-Encoding"] == "gzip" and "Accept-Encoding" in res.headers["Vary"], path
        assert kind in res.headers["Content-Type"]
        assert int(res.headers["Content-Length"]) == len(res.data) < len(plain.data) / 2
        assert gzip.decompress(res.data) == plain.data, path
    again = client.get("/static/app.js", headers=GZ)                     # the kept copy
    assert gzip.decompress(again.data) == client.get("/static/app.js").data


def test_pictures_fonts_and_small_answers_are_left_as_they_are(client):
    for path in ("/static/icon-192.png", "/static/fonts/inter-latin-wght-normal.woff2", "/api/me"):
        res = client.get(path, headers=GZ)
        assert res.status_code == 200 and "Content-Encoding" not in res.headers, path


def test_a_script_asked_for_by_its_version_is_kept_for_a_year(client):
    html = client.get("/collection").get_data(as_text=True)
    v = re.search(r"/static/style\.css\?v=(\w+)", html).group(1)
    cc = client.get(f"/static/style.css?v={v}").headers["Cache-Control"]
    assert "max-age=31536000" in cc and "immutable" in cc and "public" in cc and "no-cache" not in cc
    # An old page asking for an old version gets today's file, and may not keep it.
    assert client.get("/static/style.css?v=0000000000").headers["Cache-Control"] == "no-cache"
    assert client.get("/static/style.css").headers["Cache-Control"] == "no-cache"
    assert "max-age=2592000" in client.get("/static/fonts/inter-latin-wght-normal.woff2").headers["Cache-Control"]
    assert client.get("/static/nope.js?v=1").status_code == 404
    # The page itself is still checked every time.
    assert client.get("/collection").headers["Cache-Control"] == "no-cache"


def test_unchanged_data_is_not_sent_again(client):
    first = client.get("/api/collection")
    tag = first.headers["ETag"]
    assert tag.startswith('W/"') and first.headers["Cache-Control"] == "private, no-cache"
    same = client.get("/api/collection", headers={"If-None-Match": tag})
    assert same.status_code == 304 and same.data == b""
    # The gzipped answer carries the same tag, and it works the same way.
    zipped = client.get("/api/collection", headers=GZ)
    assert zipped.headers["ETag"] == tag
    assert client.get("/api/collection", headers={**GZ, "If-None-Match": tag}).status_code == 304
    # Something changed: the whole answer again, with a new tag.
    client.post("/api/prefs", json={"set": {"mtg-theme": "dark"}})
    old = client.get("/api/prefs").headers["ETag"]
    client.post("/api/prefs", json={"set": {"mtg-theme": "light"}})
    res = client.get("/api/prefs", headers={"If-None-Match": old})
    assert res.status_code == 200 and res.headers["ETag"] != old
    assert json.loads(res.data)["values"]["mtg-theme"] == "light"
    # Only for looking: a POST answer is never "same as before".
    assert "ETag" not in client.post("/api/prefs", json={"set": {}}).headers


def test_streams_are_never_held_back(client):
    app = client.application
    big = "x" * 50_000

    @app.get("/api/test-stream")
    def test_stream():
        return app.response_class((c for c in [big]), mimetype="application/json")

    res = client.get("/api/test-stream", headers=GZ)
    assert "Content-Encoding" not in res.headers and "ETag" not in res.headers and res.get_data(as_text=True) == big
