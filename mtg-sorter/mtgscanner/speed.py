"""Getting pages and data to the browser fast, most of all to a phone on cellular.

Three things, all decided per answer once every other part of the app is done with it:

- Text (pages, scripts, styles, JSON, CSV) is sent gzipped, 4 to 15 times smaller. A static
  file is squeezed once and kept, since it only changes with an update.
- A JSON answer to a GET carries a fingerprint of its contents (an ETag). The browser sends
  it back the next time, and when nothing changed the answer is just "304, same as before":
  opening Collection again doesn't download the whole collection again.
- A script or style asked for by its version (/static/app.js?v=3f9c2a1b, see assets.py) can
  never change under that address, so the browser keeps it for a year without asking.
  Fonts and icons are kept for a while too.

Streams (the camera picture) and answers that are already compressed are left alone.
"""

import gzip
import hashlib

from flask import request

from . import assets

TEXT = {"text/html", "text/css", "text/javascript", "application/javascript", "application/json",
        "image/svg+xml", "text/plain", "text/csv", "text/xml", "application/xml", "application/manifest+json"}
MIN_GZIP = 1024              # smaller answers fit in one packet anyway
YEAR = 365 * 24 * 3600
KEPT = {"fonts/": 30 * 24 * 3600, ".png": 24 * 3600, ".woff2": 30 * 24 * 3600}
_squeezed: dict[tuple[str, str], bytes] = {}   # (path, etag): gzipped static file


def keep_static(resp, web_dir, name: str):
    """How long the browser may keep a static file without asking again."""
    if resp.status_code not in (200, 304):
        return resp
    asked = request.args.get("v", "")
    if asked and asked == assets.version(web_dir, name):
        resp.cache_control.no_cache = None
        resp.cache_control.public = True
        resp.cache_control.max_age = YEAR
        resp.cache_control.immutable = True
        return resp
    for mark, seconds in KEPT.items():
        if name.startswith(mark) or name.endswith(mark):
            resp.cache_control.no_cache = None
            resp.cache_control.public = True
            resp.cache_control.max_age = seconds
            break
    return resp


def _same_as_before(resp):
    """Fingerprint a JSON answer; answer 304 when the browser already has exactly this."""
    if (request.method != "GET" or resp.status_code != 200 or resp.mimetype != "application/json"
            or resp.is_streamed or resp.direct_passthrough or "ETag" in resp.headers
            or "Content-Encoding" in resp.headers or not request.path.startswith("/api/")):
        return resp
    resp.set_etag(hashlib.sha1(resp.get_data()).hexdigest()[:20], weak=True)
    if "Cache-Control" not in resp.headers:
        resp.headers["Cache-Control"] = "private, no-cache"   # keep it, but always ask first
    return resp.make_conditional(request)


def _gzip(resp):
    if (resp.status_code != 200 or request.method == "HEAD" or resp.mimetype not in TEXT
            or "Content-Encoding" in resp.headers or "Content-Range" in resp.headers
            or "gzip" not in request.headers.get("Accept-Encoding", "").lower()):
        return resp
    static = resp.direct_passthrough
    if resp.is_streamed and not static:
        return resp                       # a live stream: never held back to squeeze it
    etag = resp.headers.get("ETag", "")
    key = (request.path, etag) if static and etag else None
    data = _squeezed.get(key) if key else None
    if data is None:
        try:
            resp.direct_passthrough = False
            raw = resp.get_data()
        except (RuntimeError, OSError):
            return resp
        if len(raw) < MIN_GZIP:
            return resp
        data = gzip.compress(raw, compresslevel=9 if key else 6)
        if key:
            if len(_squeezed) > 300:
                _squeezed.clear()
            _squeezed[key] = data
    resp.direct_passthrough = False
    resp.set_data(data)                   # also sets Content-Length
    resp.headers["Content-Encoding"] = "gzip"
    resp.vary.add("Accept-Encoding")
    if etag:                              # the same file, other bytes: only "weakly" the same
        tag, _ = resp.get_etag()
        resp.set_etag(tag, weak=True)
    return resp


def install(app):
    """Call this before anything else adds an after_request hook: Flask runs them last
    registered first, so this one sees each answer in its final form."""
    from . import system

    @app.after_request
    def fast_answers(resp):
        if request.path.startswith("/api/"):
            # Which version answered: an open page compares it with the one it loaded from.
            resp.headers["X-SortR-Version"] = system.APP_VERSION
        return _gzip(_same_as_before(resp))
