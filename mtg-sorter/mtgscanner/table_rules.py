"""What each button on the life counter does to a game: the one set of rules.

A game is a plain dictionary (it is sent to the phones as it is). `apply` changes it by one
step. webui/game.js does exactly the same in the browser, so a tap shows at once on the
phone that made it and comes out the same here (test_table.py plays both side by side).

{"start": 40, "seats": [{"id", "name", "deck", "life", "poison", "energy", "exp", "rad",
 "cmd": {seat id: [from its commander, from its partner]}, "partner", "out"}],
 "monarch": seat id | None, "initiative": seat id | None, "day": None | "day" | "night",
 "first": seat id | None, "turn": None | {"seat", "round", "k", "at", "ms", "paused"},
 "times": {seat id: [seconds, turns]}, "began": ms | None,
 "planes": None | {"seed", "at", "rolls"}, "said": None | {"what", "n", "seat", "at"}}
"""

COUNTERS = ("poison", "energy", "exp", "rad")
MARKS = ("monarch", "initiative")
MAX_SEATS = 6
MOST = 9999
LONGEST_TURN = 3600       # a turn left running overnight counts as an hour at most
DICE = {"coin": 2, "d6": 6, "d20": 20, "plane": 6}


def clamp(n: int, low: int, high: int) -> int:
    return max(low, min(high, n))


def whole(value, low: int = -MOST, high: int = MOST) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("That has to be a whole number")
    return clamp(value, low, high)


def text(value, length: int) -> str:
    return " ".join(str(value if value is not None else "").split())[:length].strip()


def new_seat(seat_id: str, name: str, start: int, deck: str = "") -> dict:
    return {"id": seat_id, "name": text(name, 24) or "Player", "deck": text(deck, 80), "life": start, "poison": 0,
            "energy": 0, "exp": 0, "rad": 0, "cmd": {}, "partner": False, "out": None}


def new_game(start: int = 40, seats: list | None = None) -> dict:
    return {"start": start, "seats": seats or [], "monarch": None, "initiative": None, "day": None, "first": None,
            "turn": None, "times": {}, "began": None, "planes": None, "said": None}


def find(game: dict, seat_id) -> dict:
    seat = next((s for s in game["seats"] if s["id"] == seat_id), None)
    if seat is None:
        raise ValueError("That player isn't at the table any more")
    return seat


def is_out(seat: dict) -> bool:
    """Out of the game: by the numbers, unless someone said otherwise (a card that stops you losing)."""
    if seat["out"] is not None:
        return seat["out"]
    return seat["life"] <= 0 or seat["poison"] >= 10 or any(n >= 21 for hits in seat["cmd"].values() for n in hits)


def standing(game: dict) -> list[dict]:
    return [s for s in game["seats"] if not is_out(s)]


def last_one(game: dict) -> str | None:
    """The player who won: the only one still in, once there were at least two."""
    left = standing(game)
    return left[0]["id"] if len(left) == 1 and len(game["seats"]) > 1 else None


def _spent(turn: dict, now: int) -> int:
    return clamp(turn["ms"] + (0 if turn["paused"] else max(0, now - turn["at"])), 0, LONGEST_TURN * 1000)


def _clock_in(game: dict, now: int):
    """Add the turn that's ending to its player's time."""
    turn = game["turn"]
    if turn:
        had = game["times"].get(turn["seat"], [0, 0])
        game["times"][turn["seat"]] = [had[0] + _spent(turn, now) // 1000, had[1] + 1]


def _begin(game: dict, seat_id: str, now: int, round_: int = 1, k: int = 1):
    game["turn"] = {"seat": seat_id, "round": round_, "k": k, "at": now, "ms": 0, "paused": False}
    if game["planes"]:
        game["planes"]["rolls"] = 0


def _next(game: dict, now: int):
    turn, seats = game["turn"], game["seats"]
    ids = [s["id"] for s in seats]
    at, first = ids.index(turn["seat"]), ids.index(game["first"])
    round_ = turn["round"]
    for step in range(1, len(seats) + 1):
        i = (at + step) % len(seats)
        if i == first:
            round_ += 1
        if not is_out(seats[i]):
            _clock_in(game, now)
            _begin(game, seats[i]["id"], now, round_, turn["k"] + 1)
            return


def apply(game: dict, op: dict, now: int):
    """Do one step. `now` is the time in milliseconds; `op["r"]` is what the dice showed."""
    do = op.get("do")
    if do == "life":
        seat = find(game, op.get("seat"))
        seat["life"] = clamp(seat["life"] + whole(op.get("by")), -MOST, MOST)
    elif do == "count":
        seat, what = find(game, op.get("seat")), op.get("what")
        if what not in COUNTERS:
            raise ValueError("There's no counter like that")
        seat[what] = clamp(seat[what] + whole(op.get("by")), 0, MOST)
    elif do == "cmd":
        seat, other = find(game, op.get("seat")), find(game, op.get("from"))
        which = 1 if op.get("which") == 1 else 0
        hits = seat["cmd"].setdefault(other["id"], [0, 0])
        was = hits[which]
        hits[which] = clamp(was + whole(op.get("by")), 0, MOST)
        seat["life"] = clamp(seat["life"] - (hits[which] - was), -MOST, MOST)
    elif do == "partner":
        find(game, op.get("seat"))["partner"] = op.get("on") is True
    elif do == "mark":
        what, seat_id = op.get("what"), op.get("seat")
        if what not in MARKS:
            raise ValueError("There's nothing like that to hold")
        game[what] = find(game, seat_id)["id"] if seat_id is not None else None
    elif do == "day":
        game["day"] = op.get("to") if op.get("to") in ("day", "night") else None
    elif do == "name":
        seat = find(game, op.get("seat"))
        if "name" in op:
            seat["name"] = text(op["name"], 24) or seat["name"]
        if "deck" in op:
            seat["deck"] = text(op["deck"], 80)
    elif do == "out":
        find(game, op.get("seat"))["out"] = op.get("to") if isinstance(op.get("to"), bool) else None
    elif do == "move":
        ids = [s["id"] for s in game["seats"]]
        i = ids.index(find(game, op.get("seat"))["id"])
        j = (i + (1 if whole(op.get("by")) > 0 else -1)) % len(ids)
        game["seats"][i], game["seats"][j] = game["seats"][j], game["seats"][i]
    elif do == "begin":            # this player goes first, and the clock starts
        seat = find(game, op.get("seat"))
        game["first"], game["times"], game["began"] = seat["id"], {}, now
        _begin(game, seat["id"], now)
    elif do == "next":
        turn = game["turn"]
        if turn and op.get("k") == turn["k"]:       # two phones pressing it together pass one turn, not two
            _next(game, now)
    elif do == "turn":             # put the turn right without counting it
        seat, turn = find(game, op.get("seat")), game["turn"]
        if turn:
            _begin(game, seat["id"], now, turn["round"], turn["k"] + 1)
    elif do == "pause":
        turn = game["turn"]
        if turn and turn["paused"] != (op.get("on") is True):
            turn["ms"], turn["at"], turn["paused"] = _spent(turn, now), now, not turn["paused"]
    elif do == "clock_off":
        game["turn"], game["first"], game["times"], game["began"] = None, None, {}, None
    elif do == "roll":
        what, r = op.get("what"), whole(op.get("r"), 1, MOST)
        if what == "first":
            left = standing(game)
            if not left:
                raise ValueError("Nobody is left to go first")
            seat = left[(r - 1) % len(left)]
            game["said"] = {"what": "first", "n": 0, "seat": seat["id"], "at": now}
            if not game["turn"]:
                game["first"], game["times"], game["began"] = seat["id"], {}, now
                _begin(game, seat["id"], now)
        elif what in DICE:
            n = (r - 1) % DICE[what] + 1
            game["said"] = {"what": what, "n": n, "seat": None, "at": now}
            if what == "plane" and game["planes"]:
                game["planes"]["rolls"] += 1
                if n == 1:         # the planeswalk side: off to the next plane
                    game["planes"]["at"] += 1
        else:
            raise ValueError("There's no dice like that")
    elif do == "planes":
        game["planes"] = {"seed": whole(op.get("r"), 1, MOST), "at": 0, "rolls": 0} if op.get("on") is True else None
    elif do == "walk":
        if game["planes"]:
            game["planes"]["at"] += 1
    elif do == "add":
        if len(game["seats"]) >= MAX_SEATS:
            raise ValueError(f"Up to {MAX_SEATS} players")
        seat_id = text(op.get("id"), 12)
        if not seat_id or any(s["id"] == seat_id for s in game["seats"]):
            raise ValueError("That seat is taken")
        game["seats"].append(new_seat(seat_id, op.get("name"), game["start"], op.get("deck")))
    elif do == "remove":
        _remove(game, find(game, op.get("seat"))["id"], now)
    elif do == "new":
        start = whole(op["start"], 1, 999) if "start" in op else game["start"]
        fresh = new_game(start, [new_seat(s["id"], s["name"], start, s["deck"]) | {"partner": s["partner"]}
                                 for s in game["seats"]])
        game.clear()
        game.update(fresh)
    else:
        raise ValueError("The table doesn't know that button")


def _remove(game: dict, seat_id: str, now: int):
    ids = [s["id"] for s in game["seats"]]
    turn, after = game["turn"], ids[(ids.index(seat_id) + 1) % len(ids)]
    game["seats"] = [s for s in game["seats"] if s["id"] != seat_id]
    for s in game["seats"]:
        s["cmd"].pop(seat_id, None)
    game["times"].pop(seat_id, None)
    for what in MARKS:
        if game[what] == seat_id:
            game[what] = None
    if not game["seats"]:
        game["turn"], game["first"] = None, None
        return
    if game["first"] == seat_id:
        game["first"] = after
    if turn and turn["seat"] == seat_id:
        _begin(game, after, now, turn["round"], turn["k"] + 1)


def as_log(game: dict, winner: str, now: int) -> dict:
    """The finished game, as the games log keeps it: the players in turn order."""
    seats = game["seats"]
    ids = [s["id"] for s in seats]
    if winner not in ids:
        raise ValueError("Pick who won")
    times, turn = {k: list(v) for k, v in game["times"].items()}, game["turn"]
    if turn:
        had = times.get(turn["seat"], [0, 0])
        times[turn["seat"]] = [had[0] + _spent(turn, now) // 1000, had[1] + 1]
    first = ids.index(game["first"]) if game["first"] in ids else 0
    order = seats[first:] + seats[:first]
    players = []
    for s in order:
        secs, count = times.get(s["id"], [0, 0])
        players.append({"name": s["name"], "deck": s["deck"]} | ({"secs": secs, "turns": count} if count else {}))
    return {"players": players, "winner": [s["id"] for s in order].index(winner), "turns": turn["round"] if turn else None,
            "minutes": max(1, (now - game["began"] + 30000) // 60000) if game["began"] else None,
            "seated": game["first"] is not None}
