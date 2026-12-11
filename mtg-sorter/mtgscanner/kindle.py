"""The Kindle page (/kindle): a control panel for the sorter made for a Kindle e-reader's
web browser (Nic's Kindle Colorsoft, 2026-12-04), propped next to the machine.

An e-ink browser is slow and old, so this page is built here on the server: plain HTML,
no scripts, big buttons that are ordinary forms (POST /kindle/do, then back to /kindle),
and the page reloads itself every few seconds while the machine sorts. It shows the same
things as the Machine page's Start sorting box and the Machine health page: what the
machine is doing, Start / Stop / Home, the choice for a card waiting on the bed, this run's
counts and bins, and the health problems.

The buttons go through the same routes as the website's (Start sorting, Stop, Home, and the
waiting card's choice), so the same rules hold: on the server they are sent on to the Pi,
the Machine permission is needed, and nothing moves while a run drives the machine.

/kindle/login is a login form that works without scripts, for a browser that can't run the
website's own login page. Logging out is /kindle/logout.
"""

import html
import time
from urllib.parse import quote

from flask import make_response, redirect, request

from . import accounts, security

REFRESH_RUNNING = 8     # seconds between reloads while a run goes
REFRESH_IDLE = 30
ACTIONS = {"start": "sort_start", "stop": "sort_stop", "home": "machine_home"}
DECISIONS = {"retry", "fallback", "stop"}


def _esc(value) -> str:
    return html.escape("" if value is None else str(value))


def _money(value) -> str:
    try:
        return f"CA${float(value or 0):,.2f}"
    except (TypeError, ValueError):
        return "CA$0.00"


def headline(status: dict | None, error: str | None = None) -> tuple[str, str, str]:
    """(title, detail, tone) for the big box. tone: idle, good, warn or bad."""
    if error:
        return "Sorter not reachable", error, "bad"
    status = status or {}
    sorted_cards = sum(t.get("cards") or 0 for t in status.get("tally") or [])
    waiting = status.get("waiting")
    if waiting:
        title = "A bin is full" if waiting.get("kind") == "full" else "A card needs you"
        return title, waiting.get("message") or waiting.get("name") or "Choose below", "warn"
    if status.get("running"):
        return "Sorting", f"{sorted_cards} card{'' if sorted_cards == 1 else 's'} so far", "good"
    if status.get("done"):
        return "Stopped", str(status["done"]), "idle"
    return "Ready", "Load the hopper and press Start", "idle"


def run_time(started_at, now=None) -> str:
    if not started_at:
        return ""
    s = max(0, int(round((now or time.time()) - float(started_at))))
    if s < 60:
        return f"{s} s"
    m = s // 60
    return f"{m} min" if m < 60 else f"{m // 60} h {m % 60} min"


def _button(action: str, label: str, tone: str, disabled: bool = False) -> str:
    dis = " disabled" if disabled else ""
    return (f'<form method="post" action="/kindle/do"><input type="hidden" name="action" value="{action}">'
            f'<button class="b {tone}"{dis}>{_esc(label)}</button></form>')


def render(status: dict | None, error: str | None, health: dict | None, message: str = "",
           auto: bool = True, can_move: bool = True, who: str | None = None) -> str:
    title, detail, tone = headline(status, error)
    status = status or {}
    running = bool(status.get("running"))
    waiting = status.get("waiting")
    refresh = REFRESH_RUNNING if (running or waiting) else REFRESH_IDLE
    meta = f'<meta http-equiv="refresh" content="{refresh}; url=/kindle">' if auto else ""

    if not can_move:
        buttons = '<p class="note">Your account can look but not move the machine.</p>'
    elif waiting:
        buttons = ('<div class="row">'
                   + _button("retry", "Carry on" if waiting.get("kind") == "full" else "Look again", "blue")
                   + _button("fallback", "Unread bin", "amber")
                   + _button("stopwait", "Stop", "red") + "</div>")
    elif running:
        buttons = '<div class="row">' + _button("stop", "Stop", "red") + "</div>"
    else:
        buttons = ('<div class="row">' + _button("start", "Start sorting", "green", bool(error))
                   + _button("home", "Home", "grey", bool(error)) + "</div>")

    counts = status.get("counts") or {}
    jams = (counts.get("stuck") or 0) + (counts.get("double") or 0)
    cells = "".join(f'<td><b>{n}</b><br>{label}</td>' for label, n in (
        ("Saved", counts.get("saved") or 0), ("Unsure", counts.get("unsure") or 0),
        ("Unread", counts.get("unknown") or 0), ("Jams", jams)))
    bins = "".join(
        f'<tr><td>Bin {_esc(t.get("bin"))}{(" · " + _esc(t["label"])) if t.get("label") and t["label"] != "Bin " + str(t.get("bin")) else ""}</td>'
        f'<td class="n">{_esc(t.get("cards"))}</td></tr>' for t in status.get("tally") or [])
    full = status.get("full") or []
    run_line = ""
    if running and status.get("started_at"):
        run_line = f'<p class="sub">Running {run_time(status["started_at"])} · {_money(status.get("value"))} saved</p>'

    warn = status.get("warning")
    warn_html = f'<p class="warn">{_esc(warn)}</p>' if warn and not waiting else ""
    msg_html = f'<p class="warn">{_esc(message)}</p>' if message else ""

    h_html = ""
    if health:
        overall = health.get("overall") or "unknown"
        lines = []
        temp = (health.get("pi") or {}).get("temperature_c")
        if isinstance(temp, (int, float)):
            lines.append(f"Pi {temp:.0f} °C")
        lines += [p.get("text") for p in (health.get("problems") or [])[:4] if p.get("text")]
        items = "".join(f"<li>{_esc(x)}</li>" for x in lines) or "<li>No problems</li>"
        h_html = f'<div class="box"><h2>Health: {_esc(overall)}</h2><ul>{items}</ul></div>'

    now = time.strftime("%H:%M:%S")
    auto_link = ('<a href="/kindle?auto=0">Stop reloading</a>' if auto else '<a href="/kindle">Reload on its own</a>')
    who_html = f" · {_esc(who)} · <a href=\"/kindle/logout\">Log out</a>" if who else ""
    return f"""<!doctype html>
<html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
{meta}<title>SortR Kindle</title>
<style>
body{{font-family:sans-serif;margin:0;padding:14px;background:#fff;color:#000;font-size:22px}}
h1{{font-size:26px;margin:0 0 10px}} h2{{font-size:24px;margin:0 0 8px}}
.top{{display:flex;justify-content:space-between;align-items:baseline}}
.top a,.foot a{{color:#000}}
.status{{border:6px solid #000;border-radius:14px;padding:14px;margin:0 0 14px}}
.status.good{{border-color:#1a7f37}} .status.warn{{border-color:#c2410c;border-style:double;border-width:10px}}
.status.bad{{border-color:#b91c1c;border-style:dashed}}
.status .t{{font-size:44px;font-weight:bold;margin:0}} .status .d{{font-size:24px;margin:6px 0 0}}
.sub{{margin:6px 0 0;font-size:20px}}
.row{{display:flex;gap:12px;margin:0 0 14px}} .row form{{flex:1;margin:0}}
.b{{width:100%;min-height:110px;font-size:32px;font-weight:bold;border:4px solid #000;border-radius:14px;color:#fff;background:#333}}
.b.green{{background:#1a7f37}} .b.red{{background:#b91c1c}} .b.blue{{background:#1d4ed8}}
.b.amber{{background:#b45309}} .b.grey{{background:#fff;color:#000}} .b[disabled]{{opacity:.4}}
.warn{{border:3px solid #000;background:#fde68a;padding:10px;border-radius:10px;font-weight:bold}}
.note{{font-style:italic}}
.box{{border:2px solid #000;border-radius:12px;padding:12px;margin:0 0 14px}}
table{{width:100%;border-collapse:collapse}} .counts td{{text-align:center;font-size:20px;padding:4px}}
.counts b{{font-size:36px}} .bins td{{border-top:1px solid #000;padding:6px 2px}} .n{{text-align:right;font-weight:bold}}
ul{{margin:0;padding-left:24px}} .foot{{font-size:18px}}
</style></head>
<body>
<div class="top"><h1>SortR</h1><span class="foot">{now} · <a href="/kindle">Refresh</a></span></div>
<div class="status {tone}"><p class="t">{_esc(title)}</p><p class="d">{_esc(detail)}</p>{run_line}</div>
{warn_html}{msg_html}{buttons}
<div class="box"><h2>This run</h2><table class="counts"><tr>{cells}</tr></table>
{f'<table class="bins">{bins}</table>' if bins else ''}
{f'<p><b>Full:</b> bin {", ".join(map(str, full))}</p>' if full else ''}</div>
{h_html}
<p class="foot">{auto_link}{who_html}</p>
</body></html>"""


def login_page(message: str = "", next_path: str = "/kindle", username: str = "") -> str:
    msg = f'<p class="warn">{_esc(message)}</p>' if message else ""
    return f"""<!doctype html>
<html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>SortR Kindle</title>
<style>
body{{font-family:sans-serif;margin:0;padding:20px;font-size:24px}} h1{{font-size:34px}}
input{{display:block;width:100%;box-sizing:border-box;font-size:26px;padding:12px;margin:6px 0 18px;border:3px solid #000;border-radius:10px}}
button{{width:100%;min-height:100px;font-size:32px;font-weight:bold;color:#fff;background:#1d4ed8;border:4px solid #000;border-radius:14px}}
.warn{{border:3px solid #000;background:#fde68a;padding:10px;border-radius:10px;font-weight:bold}}
</style></head><body>
<h1>SortR · Log in</h1>{msg}
<form method="post" action="/kindle/login">
<input type="hidden" name="next" value="{_esc(next_path)}">
<label>Username<input name="username" value="{_esc(username)}" autocapitalize="none" autocorrect="off"></label>
<label>Password<input name="password" type="password"></label>
<button>Log in</button>
</form></body></html>"""


def _html(body: str, status: int = 200):
    resp = make_response(body, status)
    resp.headers["Content-Type"] = "text/html; charset=utf-8"
    resp.headers["Cache-Control"] = "no-store"
    return resp


def add_kindle_routes(app, machine, run):
    """Needs the sort run (sort_run.py) and Machine routes already added: the buttons use
    the same view functions as the website's."""

    def call(endpoint: str):
        """Run one of the website's own routes for this request, and its answer as
        (data, error)."""
        resp = app.make_response(app.view_functions[endpoint]())
        data = resp.get_json(silent=True) or {}
        if resp.status_code >= 400:
            return data, data.get("error") or f"The machine answered {resp.status_code}"
        return data, None

    def can_move() -> bool:
        return not accounts.enabled() or accounts.can("machine")

    @app.get("/kindle")
    def kindle_page():
        status, error = call("sort_status") if can_move() else (None, None)
        health = None
        if can_move():
            health, _ = call("machine_health")
        message = request.args.get("msg", "")[:300]
        who = accounts.current() if accounts.enabled() else None
        return _html(render(status, error, health, message, request.args.get("auto") != "0", can_move(), who))

    @app.post("/kindle/do")
    def kindle_do():
        action = request.form.get("action", "")
        error = None
        if action in ACTIONS:
            _, error = call(ACTIONS[action])
        elif action in DECISIONS or action == "stopwait":
            decision = "stop" if action == "stopwait" else action
            try:
                if run is not None:
                    run.decide(decision)
                else:
                    machine.sort_decide(decision)
            except (ValueError, RuntimeError) as e:
                error = str(e)
        else:
            error = "Unknown button"
        # Back to the page (303: the browser loads it, not posts again on Refresh).
        return redirect("/kindle" + (f"?msg={quote(error)}" if error else ""), code=303)

    @app.get("/kindle/login")
    def kindle_login_page():
        return _html(login_page(next_path=_safe_next(request.args.get("next"))))

    @app.post("/kindle/login")
    def kindle_login():
        nxt = _safe_next(request.form.get("next"))
        if not accounts.enabled():
            return redirect(nxt, code=303)
        username = str(request.form.get("username") or "").strip().lower()
        where = security.client_ip()
        also = accounts.login_limit(username)
        wait = accounts.take_try(where, also=also)
        if wait:
            return _html(login_page(f"Too many wrong passwords. Wait {accounts.wait_words(wait)} and try again",
                                    nxt, username), 429)
        if not accounts.check_password(username, request.form.get("password")):
            return _html(login_page("That username and password don't match", nxt, username), 403)
        accounts.clear_tries(where, also_key=also and also[0])
        resp = redirect(nxt, code=303)
        resp.set_cookie(accounts.COOKIE, accounts.session_token(username), max_age=accounts.DAYS * 86400,
                        httponly=True, samesite="Lax", secure=security.via_https())
        return resp

    @app.get("/kindle/logout")
    def kindle_logout():
        resp = redirect("/kindle/login", code=303)
        resp.delete_cookie(accounts.COOKIE)
        return resp


NEXT_PAGES = ("/kindle", "/kindle?auto=0")


def _safe_next(path) -> str:
    """Where to go after logging in: one of the Kindle page's own addresses, never
    whatever was asked (it could be another website)."""
    path = str(path or "")
    return next((p for p in NEXT_PAGES[::-1] if path == p), "/kindle")
