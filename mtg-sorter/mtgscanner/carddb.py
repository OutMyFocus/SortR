"""The Commander card database: every Commander-legal card, for Card lookup and the deck
builder (the part of Commander Vault that knew every card).

The scanner's own cards.db only holds the cards it can recognize. This is a separate,
small list of every card that's legal (or banned) in Commander: name, mana cost, type,
rules text, color identity, power/toughness, rarity, Game Changer and banned marks, EDHREC
rank, and the formats it's legal in. It's built on the Pi from Scryfall's "Oracle Cards" file (about 25 MB to
download) and kept as data/carddb.json, plus a gzipped copy the pages download once and
keep in the browser.

    python -m mtgscanner.carddb            # build it now
"""

import gzip
import json
import time
from pathlib import Path

import requests

from . import config

BULK_API = "https://api.scryfall.com/bulk-data/oracle-cards"
VERSION = 3                # 2: with the cards that aren't for Commander; 3: with each card's picture
SKIP_LAYOUTS = {"token", "double_faced_token", "emblem", "art_series", "scheme", "planar", "vanguard"}


def db_file() -> Path:
    return config.DATA_DIR / "carddb.json"


def gz_file() -> Path:
    return config.DATA_DIR / "carddb.json.gz"


def info() -> dict:
    """How many cards the database has and when it was built ({} if there's none yet)."""
    path = db_file()
    if not path.exists():
        return {}
    try:
        with path.open(encoding="utf-8") as f:
            head = f.read(200)
        meta = json.loads(head[:head.index(',"cards"')] + "}")
    except (OSError, ValueError):
        meta = {}
    return {"v": meta.get("v"), "cards": meta.get("n"), "built": meta.get("built") or time.strftime(
        "%Y-%m-%dT%H:%M:%S", time.localtime(path.stat().st_mtime)), "bytes": gz_file().stat().st_size
        if gz_file().exists() else path.stat().st_size,
        # What the browser counts while downloading: it unpacks the gzip copy as it comes.
        "raw_bytes": path.stat().st_size}


def other_card(c: dict) -> dict | None:
    """A paper card that isn't for Commander decks (joke cards, planes, schemes, cards that
    aren't out yet) as a row marked "x", or None. Tokens and the like are left out."""
    layout = c.get("layout")
    if layout in SKIP_LAYOUTS - {"scheme", "planar", "vanguard"} or "paper" not in (c.get("games") or []):
        return None
    if c.get("set_type") in ("token", "memorabilia", "minigame") or (c.get("legalities") or {}).get("commander") in ("legal", "banned"):
        return None
    row = _row(c)
    row["x"] = 1
    if (c.get("released_at") or "") > time.strftime("%Y-%m-%d"):
        row["new"] = c["released_at"]
    return row


def card_row(c: dict) -> dict | None:
    """One Scryfall card as a compact row, or None if it isn't a Commander card."""
    if (c.get("legalities") or {}).get("commander") not in ("legal", "banned") or c.get("layout") in SKIP_LAYOUTS:
        return None
    return _row(c)


def _row(c: dict) -> dict:
    legal = (c.get("legalities") or {}).get("commander")
    faces = c.get("card_faces") or []
    if "oracle_text" in c:
        text = c["oracle_text"]
    elif faces:
        text = "\n//\n".join(f"{f.get('name', '')} {f.get('mana_cost', '')}\n{f.get('type_line', '')}\n"
                             f"{f.get('oracle_text', '')}" for f in faces)
    else:
        text = ""
    cost = c["mana_cost"] if "mana_cost" in c else (faces[0].get("mana_cost", "") if faces else "")
    pt = None
    if "power" in c:
        pt = f"{c['power']}/{c['toughness']}"
    elif faces and "power" in faces[0]:
        pt = f"{faces[0]['power']}/{faces[0]['toughness']}"
    row = {"n": c["name"], "m": cost or "", "v": c.get("cmc", 0), "t": c.get("type_line", ""), "o": text,
           "ci": "".join(c.get("color_identity", [])), "r": (c.get("rarity") or "")[:1]}
    if c.get("id"):
        row["i"] = c["id"]                             # its picture, on Scryfall's picture server
        if faces and "image_uris" in faces[0]:
            row["f"] = 1                               # and one of its back
    if pt:
        row["pt"] = pt
    if c.get("game_changer"):
        row["gc"] = 1
    if legal == "banned":
        row["b"] = 1
    if c.get("loyalty"):
        row["l"] = c["loyalty"]
    if c.get("edhrec_rank"):
        row["e"] = c["edhrec_rank"]
    # The formats it's legal (or restricted) and banned in, one letter each, for the Bins
    # page's format rules (card_facts.FORMATS).
    from .card_facts import FORMATS
    legalities = c.get("legalities") or {}
    row["lg"] = "".join(k for f, k in FORMATS.items() if legalities.get(f) in ("legal", "restricted"))
    banned = "".join(k for f, k in FORMATS.items() if legalities.get(f) == "banned")
    if banned:
        row["bn"] = banned
    return row


def _cards_in(path: Path):
    """Each card in a Scryfall bulk file: JSON Lines (.jsonl.gz) or one big JSON list."""
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8") as f:
        for line in f:
            line = line.strip().rstrip(",")
            if not line or line in ("[", "]"):
                continue
            try:
                yield json.loads(line)
            except ValueError:
                continue


def build(src: Path, dst: Path | None = None) -> int:
    """Turn a Scryfall Oracle Cards file into carddb.json (and its .gz). Returns the card count."""
    dst = dst or db_file()
    rows, others, seen = [], [], set()
    for c in _cards_in(src):
        if r := card_row(c):
            rows.append(r)
        elif (r := other_card(c)) and r["n"] not in seen:     # (a joke card can have six texts under one name)
            seen.add(r["n"])
            others.append(r)
    if len(rows) < 1000:
        raise RuntimeError(f"Only {len(rows)} Commander cards found in the download, so it's kept as it was")
    rows.sort(key=lambda r: r["n"])
    others.sort(key=lambda r: r["n"])
    built = time.strftime("%Y-%m-%dT%H:%M:%S")
    dst.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps({"v": VERSION, "n": len(rows), "built": built, "cards": rows, "others": others}, separators=(",", ":"),
                      ensure_ascii=False)
    tmp = dst.with_suffix(".tmp")
    tmp.write_text(text, encoding="utf-8")
    gz_tmp = dst.with_suffix(".gz.tmp")
    with gzip.open(gz_tmp, "wt", encoding="utf-8", compresslevel=9) as f:
        f.write(text)
    tmp.replace(dst)
    gz_tmp.replace(dst.with_name(dst.name + ".gz"))
    return len(rows)


def download(progress=None) -> int:
    """Download today's Oracle Cards file from Scryfall and rebuild the database."""
    headers = {"User-Agent": config.USER_AGENT, "Accept": "application/json"}
    meta = requests.get(BULK_API, headers=headers, timeout=20)
    meta.raise_for_status()
    meta = meta.json()
    url = meta.get("jsonl_download_uri") or meta["download_uri"]
    src = config.DATA_DIR / (".oracle-cards.jsonl.gz" if url.endswith(".gz") else ".oracle-cards.json")
    src.parent.mkdir(parents=True, exist_ok=True)
    try:
        with requests.get(url, headers=headers, timeout=60, stream=True) as r:
            r.raise_for_status()
            total = int(r.headers.get("content-length") or meta.get("compressed_size") or 0)
            got = 0
            with src.open("wb") as f:
                for chunk in r.iter_content(1 << 16):
                    f.write(chunk)
                    got += len(chunk)
                    if progress and total:
                        progress(f"Downloading the card list, {min(99, round(got / total * 100))}%")
        if progress:
            progress("Building the card database")
        return build(src)
    finally:
        src.unlink(missing_ok=True)


def names() -> set[str]:
    """Every card name in the database, lowercase (empty if there's no database yet)."""
    try:
        data = json.loads(db_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    return {c["n"].lower() for c in data.get("cards", [])}


_named: tuple = (None, [], {})
PICTURE = "https://cards.scryfall.io/{size}/front/{a}/{b}/{id}.webp"
SIZES = ("thumb", "grid", "display")       # 146, 488 and 672 pixels wide


def picture(name: str, size: str = "grid") -> str | None:
    """Where a card's picture is, by its name (or its front's). Scryfall's picture server has no
    limit on how many are asked for, unlike its search by name. None when the name isn't here."""
    by_popularity()
    at = _named[2].get(str(name).strip().lower())
    return at and PICTURE.format(size=size if size in SIZES else "grid", a=at[0], b=at[1], id=at)


def by_popularity() -> list[list[str]]:
    """[name, type] of every card, the most played first: what the search at the top of the
    pages looks through (webui/find.js). A small part of the database, so it loads fast."""
    global _named
    try:
        stat = db_file().stat()
        stamp = db_file(), stat.st_mtime_ns, stat.st_size
        if _named[0] != stamp:
            data = json.loads(db_file().read_text(encoding="utf-8"))
            cards = sorted(data.get("cards", []), key=lambda c: c.get("e") or 10 ** 6) + data.get("others", [])
            ids: dict[str, str] = {}
            for c in cards:
                if at := c.get("i"):
                    ids[c["n"].lower()] = at
            for c in cards:
                if at := c.get("i"):
                    ids.setdefault(c["n"].split(" // ")[0].lower(), at)
            _named = stamp, [[c["n"], c.get("t", "")] for c in cards], ids
    except (OSError, ValueError):
        return []
    return _named[1]


def send(request_headers):
    """The Flask response for /api/carddb: the gzipped file when the browser takes gzip."""
    from flask import jsonify, send_file
    if not db_file().exists():
        return jsonify({"error": "The card database isn't built yet. Settings, Commander Vault, Update now."}), 404
    gz = gz_file()
    if gz.exists() and "gzip" in (request_headers.get("Accept-Encoding") or ""):
        resp = send_file(gz, mimetype="application/json", conditional=True, max_age=0)
        resp.headers["Content-Encoding"] = "gzip"
        resp.headers["Vary"] = "Accept-Encoding"
        return resp
    return send_file(db_file(), mimetype="application/json", conditional=True, max_age=0)


if __name__ == "__main__":
    import sys
    if len(sys.argv) > 1:
        print(build(Path(sys.argv[1])), "cards")
    else:
        print(download(print), "cards")
