"""Sorting in passes (the /machine/passes page): more piles than the sorter has bins.

The sorter has four bins or so. To split cards into more piles than that (eight colors,
26 letters), they go through more than once. The first pass splits everything into a few
groups, one per bin. Then each bin that still holds more than one pile goes back into
the hopper and is split again, until every bin holds one pile. With four bins, two rounds
make up to 16 piles and three rounds up to 64.

A plan is a list of steps. Each step says what to load (everything, or one bin of an
earlier step) and which piles land in which bin. Each step is an ordinary sort run with
bin rules made here (sort_rules.py's conditions), so the Pi needs nothing new.

Cards the camera can't read, and any card that fits none of a step's piles (it was put
in the wrong stack), drop into the unread bin as on any run: put them through again.
"""

from flask import jsonify, request, send_from_directory

from . import sort_rules
from .sort_rules import cond

# The piles of each way to sort, in the order they're told apart: the first pile a card
# fits is its pile, so "Lands" comes before the colors (a land is colorless), and the pile
# with no conditions ("alts": [[]]) takes whatever is left. "alts": a card fits the pile
# when it fits every condition of one of them.


def _colors():
    one = [("White", "W"), ("Blue", "U"), ("Black", "B"), ("Red", "R"), ("Green", "G")]
    return ([{"label": "Lands", "alts": [[cond("type", types=["Land"])]]}]
            + [{"label": name, "alts": [[cond("color", mode="group", colors=[c])]]} for name, c in one]
            + [{"label": "Multicolor", "alts": [[cond("color", mode="group", colors=["M"])]]},
               {"label": "Colorless", "alts": [[cond("color", mode="group", colors=["C"])]]}])


def _types():
    order = ["Land", "Creature", "Planeswalker", "Instant", "Sorcery", "Artifact", "Enchantment"]
    names = {"Land": "Lands", "Creature": "Creatures", "Planeswalker": "Planeswalkers", "Instant": "Instants",
             "Sorcery": "Sorceries", "Artifact": "Artifacts", "Enchantment": "Enchantments"}
    return ([{"label": names[t], "alts": [[cond("type", types=[t])]]} for t in order]
            + [{"label": "Everything else", "alts": [[]]}])


def _letters():
    return ([{"label": c, "alts": [[cond("name", mode="starts", text=c)]]} for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ"]
            + [{"label": "Other names", "alts": [[]]}])


def _prices():
    steps = [(25, None, "$25 and up"), (10, 25, "$10 to $25"), (5, 10, "$5 to $10"), (2, 5, "$2 to $5"),
             (1, 2, "$1 to $2"), (0.5, 1, "50¢ to $1"), (0, 0.5, "Under 50¢")]
    return ([{"label": label, "alts": [[cond("price", min=lo, max=hi)]]} for lo, hi, label in steps]
            + [{"label": "No price", "alts": [[cond("noprice")]]}])


def _mana():
    out = [{"label": "Lands", "alts": [[cond("type", types=["Land"])]]}]
    out += [{"label": f"Mana value {n}", "alts": [[cond("mv", min=n, max=n)]]} for n in range(0, 7)]
    return out + [{"label": "Mana value 7 and up", "alts": [[cond("mv", min=7)]]}]


def _rarities():
    return [{"label": "Mythics", "alts": [[cond("rarity", values=["mythic"])]]},
            {"label": "Rares", "alts": [[cond("rarity", values=["rare"])]]},
            {"label": "Uncommons", "alts": [[cond("rarity", values=["uncommon"])]]},
            {"label": "Commons", "alts": [[cond("rarity", values=["common"])]]},
            {"label": "Lands", "alts": [[cond("type", types=["Land"])]]},
            {"label": "Tokens and promos", "alts": [[]]}]


SCHEMES = {
    "color": ("By color", "Each color in its own pile, plus multicolor, colorless and lands", _colors),
    "type": ("By card type", "Creatures, instants, sorceries, artifacts, enchantments, planeswalkers, lands", _types),
    "letter": ("A to Z", "One pile per first letter of the name, ready for a box in alphabetical order", _letters),
    "price": ("By price", "Eight price piles, from under 50¢ to $25 and up", _prices),
    "mana": ("By mana value", "Lands, then one pile per mana value, for building a curve", _mana),
    "rarity": ("By rarity", "Mythics, rares, uncommons and commons apart, lands and tokens out", _rarities),
}
MAX_BINS = 8


def bins_here(machine=None) -> tuple[list[int], int]:
    """(the bins piles can go into on this sorter, the bin kept for unread cards). The
    unread bin is a tray no rule can name when there is one (the Mault sorter's end bin);
    otherwise the last bin is kept free for them, so unread cards never mix into a pile."""
    trays = None
    if machine is not None:
        try:
            state = machine.state()
            if state.get("model") and state.get("bins"):
                trays = [int(b) for b in state["bins"]]
        except Exception:
            trays = None
    if not trays:
        try:
            trays = list(sort_rules.trays())
        except Exception:
            trays = [1, 2, 3]
    usable = sorted(b for b in trays if b in sort_rules.PASS_BINS and b != 0)[:MAX_BINS] or [1, 2, 3]
    spare = sorted(b for b in trays if b not in sort_rules.PASS_BINS and 1 <= b <= 9)
    if spare:
        return usable, spare[0]
    return usable[:-1], usable[-1]


def piles(by: str) -> list[dict]:
    if by not in SCHEMES:
        raise ValueError("Pick a way to sort: " + ", ".join(SCHEMES))
    return [p | {"i": i} for i, p in enumerate(SCHEMES[by][2]())]


def _chunks(items: list, k: int) -> list[list]:
    """Split a list into at most k runs, keeping the order, so the whole job takes as few
    sort runs as it can: as many bins as possible get one pile (they're done), and only as
    many bins as needed hold several piles and go round again. Eight piles into four bins
    is two piles alone and two bins of three, which is three runs in all, not five."""
    n = len(items)
    if n <= k:
        return [[x] for x in items]
    cap = k                      # the piles a bin can hold and still be split in the rounds left
    while cap * k < n:
        cap *= k
    again = next(j for j in range(1, k + 1) if (k - j) + j * cap >= n)   # bins that go round again
    alone = k - again
    out = [[x] for x in items[:alone]]
    rest = items[alone:]
    size, extra = divmod(len(rest), again)
    at = 0
    for i in range(again):
        take = size + (1 if i < extra else 0)
        out.append(rest[at:at + take])
        at += take
    return out


def _span(group: list[dict], by: str) -> str:
    """A short name for a bin holding these piles: "A to G", "White + Blue"."""
    labels = [p["label"] for p in group]
    if len(labels) == 1:
        return labels[0]
    if by == "letter":
        letters = [x for x in labels if len(x) == 1]
        other = " + other" if len(letters) < len(labels) else ""
        if len(letters) > 2:
            return f"{letters[0]} to {letters[-1]}{other}"
        return " + ".join(letters) + other
    joined = " + ".join(labels)
    return joined if len(joined) <= 38 else f"{labels[0]} to {labels[-1]}"[:38]


def plan(by: str, bins: list[int] | None = None, unread: int | None = None) -> dict:
    """{by, label, bins, piles, steps: [{n, load: None | {step, bin, label}, round,
    bins: [{bin, label, piles: [labels], final, next: step number or None}]}]}.
    Steps are in the order to do them: a round is finished before the next starts."""
    all_piles = piles(by)
    if bins is None:
        bins, unread = bins_here()
    if len(bins) < 2:
        raise ValueError("Sorting in passes needs at least two bins")
    steps: list[dict] = []
    queue = [(all_piles, None, 1)]
    while queue:
        group, load, rnd = queue.pop(0)
        n = len(steps) + 1
        step = {"n": n, "load": load, "round": rnd, "bins": [], "_piles": group}
        steps.append(step)
        for b, part in zip(bins, _chunks(group, len(bins))):
            slot = {"bin": b, "label": _span(part, by), "piles": [p["label"] for p in part],
                    "final": len(part) == 1, "next": None, "_part": part}
            step["bins"].append(slot)
            if len(part) > 1:
                queue.append((part, {"step": n, "bin": b, "label": slot["label"]}, rnd + 1))
    # each bin that goes round again says which step takes it
    for s in steps:
        if s["load"]:
            src = steps[s["load"]["step"] - 1]
            next(x for x in src["bins"] if x["bin"] == s["load"]["bin"])["next"] = s["n"]
    return {"by": by, "label": SCHEMES[by][0], "bins": bins, "unread": unread, "piles": len(all_piles),
            "rounds": max(s["round"] for s in steps), "steps": steps}


def public(p: dict) -> dict:
    """The plan without the working lists (for the page)."""
    return {**p, "steps": [{k: v for k, v in s.items() if not k.startswith("_")}
                           | {"bins": [{k: v for k, v in b.items() if not k.startswith("_")} for b in s["bins"]]}
                           for s in p["steps"]]}


def rules_for(by: str, step: int, bins: list[int] | None = None, unread: int | None = None) -> dict:
    """The bin rules of one step of the plan, ready for a sort run."""
    p = plan(by, bins, unread)
    unread = p["unread"]
    try:
        s = p["steps"][int(step) - 1]
    except (IndexError, TypeError, ValueError):
        raise ValueError("That step isn't in the plan")
    if int(step) < 1:
        raise ValueError("That step isn't in the plan")
    where = {pile["i"]: slot["bin"] for slot in s["bins"] for pile in slot["_part"]}
    rules = []
    # In the piles' own order: the first pile a card fits is its pile.
    for pile in sorted(s["_piles"], key=lambda x: x["i"]):
        for conds in pile["alts"]:
            rules.append(sort_rules.rule(where[pile["i"]], conds))
    names = {str(b): "Not used" for b in sort_rules.PASS_BINS}
    names["0"] = "Not read, or not from this stack"
    for slot in s["bins"]:
        names[str(slot["bin"])] = slot["label"][:40]
    out = {"rules": rules, "fallback": 0, "names": names, "wanted": {"on": False}}
    if unread in sort_rules.PASS_BINS:        # the last bin, kept free for them
        out["fallback"] = unread
        names[str(unread)] = names["0"]
    elif unread:                         # a tray of its own (the end bin)
        out["unread"] = unread
        names[str(unread)] = names["0"]
    return sort_rules.clean(out)


def from_start(body: dict, machine=None) -> tuple[dict | None, bool]:
    """What a sort run's start says about passes: (the step's rules or None, save the cards).
    {"pass": {"by": "color", "step": 2}}: only step 1 can save cards (they're new); from
    step 2 on they've been saved already. "save": false never saves (re-sorting cards that
    are in the collection)."""
    save = body.get("save") is not False
    asked = body.get("pass")
    if not isinstance(asked, dict):
        return None, save
    step = asked.get("step", 1)
    bins, unread = bins_here(machine)
    if isinstance(asked.get("bins"), list) and asked["bins"]:      # the plan the page showed
        bins = [int(b) for b in asked["bins"] if isinstance(b, int) and b in sort_rules.PASS_BINS and b][:MAX_BINS]
        unread = asked.get("unread") if isinstance(asked.get("unread"), int) else unread
    rules = rules_for(str(asked.get("by")), step, bins, unread)
    try:
        first = int(step) == 1
    except (TypeError, ValueError):
        first = False
    return rules, save and first


def later_step(body: dict) -> bool:
    """Is this start a later step of sorting in passes? Its cards were saved by step 1 (or
    belong to step 1's run), so its own run never offers to add them (run_add.py)."""
    asked = body.get("pass")
    if not isinstance(asked, dict):
        return False
    try:
        return int(asked.get("step", 1)) != 1
    except (TypeError, ValueError):
        return True


def add_passes_routes(app, machine, web_dir):
    @app.get("/machine/passes")
    def passes_page():
        return send_from_directory(web_dir, "passes.html")

    @app.get("/api/machine/passes")
    def passes_plan():
        """?by=color: the plan. Without it, the ways to sort."""
        bins, unread = bins_here(machine)
        ways = [{"id": k, "label": v[0], "hint": v[1], "piles": len(v[2]())} for k, v in SCHEMES.items()]
        by = request.args.get("by")
        if not by:
            return jsonify({"ways": ways, "bins": bins, "unread": unread})
        try:
            return jsonify({"ways": ways, "bins": bins, "unread": unread, "plan": public(plan(by, bins, unread))})
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
