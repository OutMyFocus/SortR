"""The Bins page (/bins): choose what goes into each of the sorter's bins.

The rules themselves live in sort_rules.py. This adds the page, and a preview that
counts how your current collection would be split by rules you haven't saved yet.
"""

from flask import jsonify, request, send_from_directory

from . import accounts, bins_check, card_facts, deck_fill, decks, sort_rules, wishlist
from .library import holdings, read_rows
from .sort_run import SortRun, sort_only


def preview(rules: dict, items: list[dict], taken: dict | None = None, live=None) -> dict:
    """How many cards (and how much value) each bin would get, with a few examples, and
    how many cards each rule caught. Wanted cards are counted up to the listed number of
    copies, as a sort run pulls them; `taken` is filled with {name key: copies pulled}
    for wanted_summary. Copies are counted one by one, so "copies beyond 4" sends the
    fifth and later copies of a card on."""
    from .database import Card
    rules = sort_rules.ready(sort_rules.no_trades(rules))   # looked up once, not once a card
    out = {str(b): {"cards": 0, "value": 0.0, "examples": []} for b in sort_rules.BINS}
    hits = [0] * len(rules["rules"])
    want = sort_rules.wanted_counts(rules)
    w = rules.get("wanted") or {}
    limit = w.get("limit", True)
    taken = {} if taken is None else taken
    seen: dict[str, int] = {}
    counting = sort_rules.uses(rules, "copies") or sort_rules.fills(rules)
    filled: dict = {}                       # decks being filled: as if starting from nothing
    plain = sort_rules.no_finds(rules)      # for proxies

    def add(b, qty, it):
        slot = out[str(b)]
        slot["cards"] += qty
        each = (it["value"] or 0) / it["qty"] if it["qty"] else 0
        slot["value"] = round(slot["value"] + each * qty, 2)
        slot["examples"].append((it["price"] or 0, it["name"]))

    for it in items:
        card = Card(it["id"], it["name"], it["set"], it["set_name"], it["number"], it["rarity"],
                    ",".join(it["colors"]) if it["known"] else None, None, None)
        qty = it["qty"]
        key = sort_rules.wanted_for(card, rules, taken)
        if key:
            pulled = min(qty, want[key] - taken.get(key, 0)) if limit else qty
            taken[key] = taken.get(key, 0) + pulled
            add(w["bin"], pulled, it)
            qty -= pulled
        name = sort_rules.name_key(it["name"])
        # One copy at a time only when a rule counts copies or fills a deck: otherwise every copy goes the same way.
        groups = [1] * qty if counting else ([qty] if qty > 0 else [])
        for n in groups:
            seen[name] = seen.get(name, 0) + n
            mine = plain if it.get("proxy") else rules
            hit = sort_rules.rule_for(card, it["foil"], it["price"], mine, seen[name], live, owned=True, filled=filled)
            if hit and sort_rules.fills(rules):
                deck_fill.note(mine, hit, sort_rules.Ask(card, it["foil"], it["price"], seen[name], live,
                                                         mine.get("finds"), True, None, filled), filled)
            b = rules["rules"][hit - 1]["bin"] if hit else rules["fallback"]
            if w.get("on") and w.get("only") and b == w["bin"] and want:
                b = w["others"]
            if hit:
                hits[hit - 1] += n
            add(b, n, it)
    for slot in out.values():
        names = [n for _, n in sorted(slot["examples"], reverse=True)]
        slot["examples"] = list(dict.fromkeys(names))[:4]   # the most valuable, each name once
    out["_rules"] = hits
    return out


def wanted_summary(rules: dict, taken: dict) -> dict:
    """How much of the wanted list your collection already has (or a run has pulled)."""
    want = sort_rules.wanted_counts(rules)
    names = {sort_rules.name_key(c["name"]): c["name"] for c in (rules.get("wanted") or {}).get("cards", [])}
    missing = [{"name": names.get(k, k), "qty": q - taken.get(k, 0)} for k, q in want.items() if taken.get(k, 0) < q]
    return {"cards": sum(want.values()), "found": sum(min(taken.get(k, 0), q) for k, q in want.items()),
            "different": len(want), "missing": missing[:300]}


def add_bins_routes(app, scanner, web_dir):
    def body() -> dict:
        js = request.get_json(force=True, silent=True)
        return js if isinstance(js, dict) else {}

    def items():
        with scanner.lock:
            rows = read_rows(accounts.collection_csv())
        return holdings(rows, scanner.matcher, scanner.vault, getattr(scanner, "live", None))

    def members() -> list[dict]:
        """The other members with their decks, for the owner's rules (good finds for them)."""
        me = accounts.manager() or accounts.current()
        if not me or me != accounts.owner():
            return []
        out = []
        for who in accounts.circle(me):
            if who == accounts.current():
                continue
            with accounts.acting_as(who):
                theirs = [{"id": d["id"], "name": d.get("name") or "Untitled deck"} for d in decks.load_decks()]
            if theirs:
                out.append({"username": who, "name": accounts.public(who)["name"], "decks": theirs})
        return out

    def owed() -> list[dict]:
        """[{username, name, trades, cards}] for each member an accepted trade owes cards."""
        from . import offers
        out: dict[str, dict] = {}
        for t in offers.owed(accounts.current()):
            who = out.setdefault(t["to"], {"username": t["to"], "name": t["name"], "trades": 0, "cards": 0})
            who["trades"] += 1
            who["cards"] += sum(c["qty"] for c in t["cards"])
        return list(out.values())

    def answer(rules=None, run=None):
        rules = rules or sort_rules.load()
        piles = sort_rules.whose() != sort_rules.MACHINE
        taken: dict[str, int] = {}
        split = preview(rules, items(), taken, getattr(scanner, "live", None))
        hits = split.pop("_rules")
        return jsonify({
            "rules": rules,
            "custom": sort_rules.is_custom(),
            # "piles": the logged-in account's own piles for hand scans; "bins": the sorter's
            "mode": "piles" if piles else "bins",
            "can": {"bins": not accounts.enabled() or accounts.can("machine"),
                    "piles": bool(accounts.enabled() and accounts.current() and accounts.can("scan"))},
            "preview": split,
            "rule_hits": hits,
            # rules that drop your decks' own cards into the catch-all (bins_check.py)
            "held_back": bins_check.held_back(rules),
            "types": sort_rules.TYPES,
            "formats": sort_rules.FORMATS,
            "facts": card_facts.status(),
            "wanted": wanted_summary(rules, taken),
            "presets": [{"id": k, "label": v[0], "hint": v[1]} for k, v in sort_rules.PRESETS.items()],
            "colors": sort_rules.COLORS,
            "rarities": sort_rules.RARITIES,
            "bins": sort_rules.BINS,
            # the bins with a tray on this sorter; a card for any other bin (bin 0 on the
            # Mk1) drops into fallback_tray, as a sort run does it with these rules.
            # Piles are on a table: every numbered pile is real.
            "trays": [b for b in sort_rules.PASS_BINS if b] if piles else sorted(sort_rules.trays()),
            "fallback_tray": None if piles else SortRun.tray_for(rules, 0),
            "decks": [{"id": k, "name": d["name"], "ci": d["ci"], "cards": len(d["names"])}
                      for k, d in sort_rules.deck_info().items()],
            "members": members(),
            # who is owed cards in accepted trades, for a rule that pulls them out
            "trades": owed(),
            "wishlist": len(wishlist.load_items()),
            # after a save: "following" when a sort run that is going took the new rules
            "run": run,
        })

    def get():
        return answer()

    def check():
        """Rules from the page, checked but not saved, or {preset: name}."""
        js = body()
        try:
            rules = (sort_rules.preset(js["preset"], js.get("wanted")) if js.get("preset")
                     else sort_rules.from_page(js))
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        return answer(sort_rules._named(rules))

    def save():
        try:
            rules = sort_rules.save(body())
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        return answer(rules, sort_rules._tell_saved())

    def reset():
        sort_rules.reset()
        return answer(None, sort_rules._tell_saved())

    # The same four addresses twice: /api/bins for the sorter's bins, /api/piles for the
    # logged-in account's own piles (the cards it scans by hand).
    def under(prefix, which):
        def wrap(view):
            def go():
                if which != sort_rules.MACHINE and not (accounts.enabled() and accounts.current()):
                    return jsonify({"error": "Piles of your own need accounts: turn them on in Settings, Accounts."}), 400
                sort_rules.use(which)
                return view()
            return go
        name = prefix.strip("/").replace("/", "_")
        app.add_url_rule(prefix, f"{name}_get", wrap(get), methods=["GET"])
        app.add_url_rule(prefix, f"{name}_save", wrap(save), methods=["POST"])
        app.add_url_rule(prefix + "/preview", f"{name}_preview", wrap(check), methods=["POST"])
        app.add_url_rule(prefix + "/reset", f"{name}_reset", wrap(reset), methods=["POST"])

    under("/api/bins", sort_rules.MACHINE)
    under("/api/piles", "own")

    def try_card():
        """Where one card would go by the rules on the page (saved or not): {id (a printing,
        from /api/search), foil, rules}. Answers the bin, the rule that sends it there (its
        number from 1; null for the catch-all) and what the rules know about the card, so
        a rule that misses (a land read as no type at all) shows before a run."""
        from .library import lookup
        from .sorting import card_price
        js = body()
        try:
            rules = sort_rules.from_page(js["rules"]) if isinstance(js.get("rules"), dict) else sort_rules.load()
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        card = lookup(scanner, str(js.get("id") or ""))
        if card is None:
            return jsonify({"error": "That card isn't in the card database"}), 404
        foil = js.get("foil") is True
        live = getattr(scanner, "live", None)
        try:
            price = card_price(card, foil, scanner.vault, live)[0]
        except Exception:
            price = None
        w = rules.get("wanted") or {}
        wanted = bool(w.get("on") and sort_rules.wanted_for(card, rules, {}))
        piles = sort_rules.whose() != sort_rules.MACHINE
        # a sort-only run takes a card for one you own already (sort_run.py): so does this
        owned = not piles and sort_only()
        bin_no, label = sort_rules.pick(card, foil, price, rules, {}, None, live, owned)
        hit = None if wanted else sort_rules.rule_for(card, foil, price, rules, None, live, owned)
        facts = card_facts.facts(card, live)
        tray = bin_no if piles else SortRun.tray_for(rules, bin_no)
        return jsonify({
            "name": card.name, "set": (card.set_code or "").upper(), "foil": foil, "price": price,
            "bin": tray, "label": rules["names"].get(str(tray), label), "rule": hit, "wanted": wanted,
            # what it could do for a deck: "Nicer copy for Dragons: special art"
            "find": (sort_rules.said_find(rules, hit, sort_rules.Ask(card, foil, price, live=live, owned=owned)) or {}).get("text"),
            "type": facts.get("type") or "", "token": bool(facts.get("token")), "known": bool(facts.get("known")),
        })

    for prefix, which in (("/api/bins", sort_rules.MACHINE), ("/api/piles", "own")):
        def go(which=which):
            sort_rules.use(which)
            return try_card()
        app.add_url_rule(prefix + "/try", prefix.strip("/").replace("/", "_") + "_try", go, methods=["POST"])

    @app.get("/bins")
    def bins_page():
        return send_from_directory(web_dir, "bins.html")

    def trades_to_pull() -> list[dict]:
        """The open trades the logged-in member gives cards in: [{id, with, cards}]."""
        me = accounts.current() if accounts.enabled() else None
        if not me:
            return []
        from . import offers
        out = []
        for o in offers.load():
            if o.get("status") != offers.OPEN or me not in (o.get("from"), o.get("to")):
                continue
            mine = o.get("give") if o.get("from") == me else o.get("get")
            if mine:
                other = o["to"] if o.get("from") == me else o["from"]
                out.append({"id": o["id"], "with": offers.name_of(other), "cards": sum(c["qty"] for c in mine),
                            "_cards": mine})
        return out

    @app.get("/api/bins/wanted/sources")
    def bins_wanted_sources():
        """What the wanted list can be filled from, besides the decks: the open trades."""
        return jsonify({"trades": [{k: v for k, v in t.items() if k != "_cards"} for t in trades_to_pull()]})

    @app.post("/api/bins/wanted/list")
    def bins_wanted_list():
        """A list for the wanted panel: {text, source}. From {deck: id} (with missing: true
        only the cards the deck is still short of), {wishlist: true} or {trade: offer id}
        (the cards you give in that trade, to pull them out of your boxes)."""
        js = body()
        if js.get("trade"):
            t = next((t for t in trades_to_pull() if t["id"] == str(js["trade"])), None)
            if t is None:
                return jsonify({"error": "That trade isn't open any more"}), 404
            return jsonify({"text": "\n".join(f"{c['qty']} {c['name']}" for c in t["_cards"]),
                            "source": f"Trade with {t['with']}"})
        if js.get("deck"):
            deck = next((d for d in decks.load_decks() if d["id"] == str(js["deck"])), None)
            if deck is None:
                return jsonify({"error": "That deck isn't saved"}), 404
            name = deck.get("name") or "Deck"
            if js.get("missing"):
                with scanner.lock:
                    rows = read_rows(accounts.collection_csv())
                found = decks.check(deck.get("text") or "", rows, scanner.matcher, scanner.vault, None)
                short = [x for x in found["lines"] if x["missing"]]
                return jsonify({"text": "\n".join(f"{x['missing']} {x['asked']}" for x in short),
                                "source": f"{name} (still missing)"})
            return jsonify({"text": deck.get("text") or "", "source": name})
        if js.get("wishlist"):
            items = wishlist.load_items()
            return jsonify({"text": "\n".join(f"{max(1, int(i.get('qty') or 1))} {i['name']}" for i in items),
                            "source": "Wishlist"})
        return jsonify({"error": "Pick a deck or the wishlist"}), 400

    @app.post("/api/bins/wanted")
    def bins_wanted_save():
        """Change only the wanted list and keep the rest of the saved rules (the deck page's
        Pull from bulk button): {on, bin, text | cards | deck, ...}."""
        js = body()
        sort_rules.use(sort_rules.MACHINE)   # pulling from bulk is the sorter's job
        current = sort_rules.load()
        wanted = {**current.get("wanted", {}), **js}
        if js.get("deck"):
            deck = next((d for d in decks.load_decks() if d["id"] == str(js["deck"])), None)
            if deck is None:
                return jsonify({"error": "That deck isn't saved"}), 404
            wanted.update(text=deck.get("text") or "", source=deck.get("name") or "Deck")
        if "text" in js or js.get("deck"):
            wanted.pop("cards", None)
        try:
            rules = sort_rules.save({**current, "wanted": wanted})
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        return answer(rules)
