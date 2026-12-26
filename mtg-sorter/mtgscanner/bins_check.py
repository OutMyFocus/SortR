"""Are my bins working? A kept sort run held against the rules on the Bins page.

The counts on that page split the whole collection. This takes the cards of a real run
(run_log.py) instead, and says for each one which bin it dropped into and which bin the
rules on the page (saved or not) would give it. So a rule can be checked after a run, and
a change can be tried on the pile that was just sorted. Nothing is saved.

It also looks for two things in the rules that are easy to miss: bin names left over from
a ready-made setup, and cards "not in one of my decks" drops into the catch-all.
"""

import json
import time

from . import card_facts, deck_fill, sort_rules
from .sort_run import SortRun

MOST_MOVED = 200         # cards listed at most
VALUABLE = 5.0           # a card in the catch-all worth this much (CAD) is pointed out
BASICS = ("Plains", "Island", "Swamp", "Mountain", "Forest")


def _card(scanner, card_id):
    """The card from the database, else from Scryfall (a printing too new for it). Not
    library.lookup: that asks for today's price, once for every card of the run."""
    card_id = str(card_id or "")
    card = scanner.matcher.find_card(card_id) if card_id else None
    live = getattr(scanner, "live", None)
    if card is None and live and card_id and (card := live.card(card_id)):
        scanner.matcher.remember(card)
    return card


def check(run: dict, rules: dict, scanner, owned: dict | None = None) -> dict:
    """{"cards", "same", "left_out", "moved": [...], "went": {bin: n}, "would": {bin: n},
    "hits": [cards per rule], "valuable": [...]}. `rules` are resolved (sort_rules.resolve);
    `owned`: {name key: copies in the collection now}, for a rule that counts copies."""
    live = getattr(scanner, "live", None)
    plain = sort_rules.no_finds(rules)
    rows, left_out = [], 0
    for c in run.get("cards") or []:
        if not isinstance(c, dict) or c.get("status") != "saved":
            continue             # nothing fed, or not read: no rule was asked
        # sent somewhere by hand, or by "Sets in this pile": not by a rule either
        card = None if c.get("by_hand") == "unread bin (bin full)" or c.get("other_set") else _card(scanner, c.get("id"))
        if card is None or not isinstance(c.get("bin"), int):
            left_out += 1
        else:
            rows.append((c, card))
    # The cards this run saved are in the collection by now: count copies from before it.
    before = dict(owned or {})
    for c, card in rows:
        if not c.get("resort") or c.get("added"):
            key = sort_rules.name_key(card.name)
            before[key] = max(0, before.get(key, 0) - 1)
    went, would, seen, taken, found, filled = {}, {}, {}, {}, {}, {}
    hits, moved, valuable, same = [0] * len(rules["rules"]), [], [], 0
    for c, card in rows:
        proxy = bool(run.get("proxy"))
        use = {**plain, "wanted": {}} if proxy else rules
        foil, price, key = bool(c.get("foil")), 0.0 if proxy else c.get("price"), sort_rules.name_key(card.name)
        seen[key] = seen.get(key, 0) + 1
        copy = before.get(key, 0) + seen[key]
        wanted = sort_rules.wanted_for(card, use, taken)
        n = None if wanted else sort_rules.rule_for(card, foil, price, use, copy, live, True, found, filled)
        bin_no = SortRun.tray_for(rules, sort_rules.pick(card, foil, price, use, taken, copy, live, True,
                                                        found, filled)[0])
        find = None if proxy else sort_rules.deck_finds.find(card, foil, price, rules.get("finds"), owned=True,
                                                             taken=found, live=live)
        if find:
            sort_rules.deck_finds.note(found, card, find)
        if wanted:
            taken[wanted] = taken.get(wanted, 0) + 1
        if n and sort_rules.fills(rules):
            deck_fill.note(use, n, sort_rules.Ask(card, foil, price, copy, live, use.get("finds"), True, found, filled), filled)
        if n:
            hits[n - 1] += 1
        went[c["bin"]] = went.get(c["bin"], 0) + 1
        would[bin_no] = would.get(bin_no, 0) + 1
        row = {"n": c.get("n"), "name": card.name, "set": (card.set_code or "").upper(), "foil": foil,
               "price": c.get("price"), "went": c["bin"], "would": bin_no, "rule": n, "wanted": bool(wanted)}
        if bin_no == c["bin"]:
            same += 1
        else:
            moved.append(row)
        if not n and not wanted and (price or 0) >= VALUABLE:
            valuable.append(row)
    valuable.sort(key=lambda r: -r["price"])
    return {"cards": len(rows), "same": same, "left_out": left_out, "moved": moved[:MOST_MOVED],
            "moved_all": len(moved), "went": {str(k): v for k, v in went.items()},
            "would": {str(k): v for k, v in would.items()}, "hits": hits, "valuable": valuable[:12],
            "valuable_all": len(valuable)}


def _on(rules: dict, b: int) -> list:
    return [r["conds"] for r in rules["rules"] if r.get("on", True) and r["bin"] == b]


def _short(conds: list, decks: dict) -> str:
    """A bin name out of a rule's conditions: "Lands and tokens", "Finds for Krenko"."""
    main = next((c for c in conds if not c.get("not")), None)
    if main is None:
        return ""
    f = main["f"]
    if f in ("finds", "deck"):
        deck = decks.get(main["deck"], {}).get("name") if main["deck"] else "my decks"
        return "" if not deck else (f"Finds for {deck}" if f == "finds"
                                    else f"Fits {deck}" if main["how"] == "colors" else f"In {deck}")
    if f == "type" and main["types"] and main.get("mode") != "all":
        types = [t for t in main["types"] if not (t == "Basic" and "Land" in main["types"])]
        words = [{"Sorcery": "Sorceries", "Legendary": "Legendaries", "Basic": "Basic lands"}.get(t, t + "s") for t in types]
        words = [words[0]] + [w.lower() for w in words[1:]]
        return words[0] if len(words) == 1 else f"{', '.join(words[:-1])} and {words[-1]}"
    if f == "price":
        lo, hi = (f"{v:g}" if v is not None else None for v in (main["min"], main["max"]))
        return f"${lo} - ${hi}" if lo and lo != "0" and hi else f"Under ${hi}" if hi else f"${lo} and up" if lo else ""
    return {"foil": "Foils", "wishlist": "On my wishlist", "copies": "Extra copies", "noprice": "No price",
            "gc": "Game Changers"}.get(f, "")


def better_names(rules: dict) -> dict:
    """{bin: name} for bins still named by a ready-made setup whose rules for that bin are
    gone ("$10+ (valuable!)" on a bin that now gets finds for a deck). A name typed by
    hand is never in it, nor a bin whose rules don't make a short name."""
    setups = [sort_rules.default_rules()] + [p[2] for p in sort_rules.PRESETS.values() if p[2]]
    decks, out = sort_rules.deck_info(), {}
    for b in sort_rules.trays():
        name, mine = rules["names"].get(str(b), ""), _on(rules, b)
        if not mine and rules["fallback"] != b:
            continue
        from_setup = [s for s in setups if s["names"].get(str(b)) == name]
        if not from_setup and name not in (f"Bin {b}", "End bin"):
            continue                                       # typed by hand
        if any(mine and _on(sort_rules.clean(s), b) == mine for s in from_setup):
            continue                                       # still what the setup said
        # a bin that is all for one deck, whatever its rules look at
        for_deck = {next((c["deck"] for c in conds if c["f"] in ("finds", "deck") and not c.get("not")), "") for conds in mine}
        deck = decks.get(for_deck.pop(), {}).get("name") if len(mine) > 1 and len(for_deck) == 1 else None
        said = [f"For {deck}"] if deck else list(dict.fromkeys(filter(None, (_short(conds, decks) for conds in mine))))
        new = ("Everything else" if not mine else " + ".join(said))
        if len(new) > 40:               # the longest a name can be: no half words
            new = new[:39].rsplit(" ", 1)[0].rstrip(" +,") + "…"
        if new and new != name:
            out[str(b)] = new
    return out


class _Named:
    def __init__(self, name):
        self.name, self.id, self.set_code, self.rarity, self.colors = name, None, "", "", None


def held_back(rules: dict) -> list[dict]:
    """[{rule (from 1), names, cards, fix}]: rules whose "not in one of my decks" sends the
    cards the decks do play to the catch-all, as no other rule takes them. "Land, not in one
    of my decks" does that to every Swamp once a deck has one. (Nic, 2026-12-26: lands for
    his decks "are just landing in the end bin".) `fix`: the rules to put in its place.
    Each deck with a bin of its own (its good finds go there) is filled there, up to the
    copies it lists, and the rule itself takes all the rest."""
    out, decks = [], sort_rules.deck_info()
    own = {}                 # deck id: the bin that is for that deck alone
    for r in rules["rules"]:
        for c in r["conds"] if r.get("on", True) else []:
            if c["f"] in ("finds", "deck") and c["deck"] in decks and not c.get("not"):
                own.setdefault(c["deck"], r["bin"])
    for i, r in enumerate(rules["rules"], 1):
        if not r.get("on", True) or r.get("match") == "any":
            continue
        held = [c for c in r["conds"] if c["f"] == "deck" and c["how"] == "list" and c.get("not")]
        rest = [c for c in r["conds"] if c not in held]
        if not held or not any(c["f"] in ("type", "typeline") and not c.get("not") for c in rest):
            continue
        chosen = {d for c in held for d in ([c["deck"]] if c["deck"] else decks) if d in decks}
        free, plain, stuck = {**r, "conds": rest}, {**rules, "finds": {}}, {}
        for key in sorted(set().union(*(decks[d]["names"] for d in chosen))) if chosen else []:
            card = _Named(key)
            if sort_rules.fits(free, card, False, 1.0) and sort_rules.rule_for(card, False, 1.0, plain) is None:
                stuck[key] = [d for d in decks if d in chosen and key in decks[d]["names"]]
        if not stuck:
            continue
        fix = [sort_rules.rule(own[d], rest + [sort_rules.cond("deck", deck=d, how="list", fill=True)])
               for d in own if any(d in ds for ds in stuck.values())] + [free]
        basics = [n for n in BASICS if n.lower() in stuck]
        names = basics + [(card_facts.row(k) or {}).get("n", k) for k in stuck if k.capitalize() not in basics]
        out.append({"rule": i, "names": names[:6], "cards": len(stuck), "fix": json.loads(json.dumps(fix))})
    return out


def add_check_routes(app, scanner, machine, own_run):
    """POST /api/bins/check {rules (on the page, else the saved ones), run (an id, else the
    newest run with cards)}. `own_run`: the SortRun when this computer has the sorter, else None and the
    Pi is asked. GET/POST /api/bins/fill: the decks being filled (deck_fill.py)."""
    from flask import jsonify, request

    from . import accounts, machine_account, run_log

    kept_answers: dict = {}      # the page asks again at every change to a rule: not the Pi each time

    def kept_for(seconds, key, ask):
        hit = kept_answers.get(key)
        if hit is None or time.monotonic() - hit[0] > seconds:
            if len(kept_answers) > 5:
                kept_answers.clear()
            hit = kept_answers[key] = (time.monotonic(), ask())
        return hit[1]

    def runs() -> list[dict]:
        return run_log.runs() if own_run else kept_for(20, "runs", machine.sort_runs)

    def record(run_id) -> dict | None:
        return run_log.read(run_id) if own_run else kept_for(20, run_id, lambda: machine.sort_run_record(run_id))

    @app.post("/api/bins/check")
    def bins_check():
        js = request.get_json(silent=True)
        js = js if isinstance(js, dict) else {}
        sort_rules.use(sort_rules.MACHINE)
        try:
            rules = sort_rules.clean(js["rules"]) if isinstance(js.get("rules"), dict) else sort_rules.load()
        except ValueError as e:
            return jsonify(error=str(e)), 400
        try:
            kept = [r for r in runs() if r.get("saved")][:12]
            pick = str(js.get("run") or (kept[0]["id"] if kept else ""))
            run = record(pick) if pick else None
        except RuntimeError as e:
            return jsonify(error=str(e)), 503
        listed = [{k: r.get(k) for k in ("id", "started_at", "saved", "running")} for r in kept]
        if not run:
            return jsonify({"run": None, "runs": listed})
        collection = accounts.collection_csv(machine_account.for_machine(accounts.current()))
        rules = sort_rules.resolve(rules, collection)
        out = check(run, rules, scanner, sort_rules.owned_before(rules, collection))
        return jsonify(out | {"run": pick, "running": bool(run.get("running")), "started_at": run.get("started_at"),
                              "runs": listed, "fallback": SortRun.tray_for(rules, rules["fallback"])})

    def count(deck=None, cards=None) -> dict:
        return own_run.fill_count(deck, cards) if own_run else machine.sort_fill(deck, cards)

    @app.get("/api/bins/fill")
    def bins_fill():
        """How far the decks being filled are (the saved rules): {"decks": deck_fill.progress}."""
        sort_rules.use(sort_rules.MACHINE)
        rules = sort_rules.load()
        if not sort_rules.fills(rules):
            return jsonify(decks=[])
        try:
            return jsonify(decks=deck_fill.progress(rules, count()))
        except RuntimeError as e:
            return jsonify(error=str(e)), 503

    @app.post("/api/bins/fill")
    def bins_fill_set():
        """{"deck": id, "full": true (it has them all) or false (count again from nothing)}."""
        js = request.get_json(silent=True) or {}
        if not isinstance(js.get("full"), bool):
            return jsonify(error='"full" must be true or false'), 400
        sort_rules.use(sort_rules.MACHINE)
        rules = sort_rules.load()
        try:
            d = next((d for d in deck_fill.progress(rules, {}) if d["deck"] == str(js.get("deck"))), None)
            if d is None:
                return jsonify(error="No rule fills that deck"), 404
            filled = count(d["deck"], {c["key"]: c["need"] for c in d["cards"]} if js["full"] else {})
        except RuntimeError as e:
            return jsonify(error=str(e)), 503
        return jsonify(decks=deck_fill.progress(rules, filled))
