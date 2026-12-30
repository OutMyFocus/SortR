"""Finding a card by its name the way people type it, for the pickers that ask the server
(the Scanner's "which card is it?", Add a card, the Wishlist, Try a card on Bins).

No accents or apostrophes needed ("urzas saga"), words in any order, run together
("lightningbolt"), and with a typo or two ("lightnig bolt"). The pages' own search does the
same in the browser (webui/find.js)."""

import re
import unicodedata

_LETTERS = str.maketrans({"æ": "ae", "œ": "oe", "ø": "o"} | dict.fromkeys("'’‘`´\".", ""))
_BETWEEN = re.compile(r"[\W_]+")
NUMBER = re.compile(r"([a-z0-9]{2,6})\s*[ #-]\s*#?([0-9]+[a-z★]?)", re.I)     # "FRA 419"


def key(name: str) -> str:
    plain = "".join(c for c in unicodedata.normalize("NFD", str(name or "").lower()) if not unicodedata.combining(c))
    return _BETWEEN.sub(" ", re.sub("_+", " blank ", plain).translate(_LETTERS)).strip()     # ("_____ Goblin")


def edits(a: str, b: str, most: int) -> int:
    """Letters to add, drop, change or swap to make a from b; more than `most` just says so."""
    if abs(len(a) - len(b)) > most:
        return most + 1
    two, one = [], list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        row = [i]
        for j, y in enumerate(b, 1):
            d = min(one[j] + 1, row[-1] + 1, one[j - 1] + (x != y))
            if i > 1 and j > 1 and x == b[j - 2] and a[i - 2] == y:
                d = min(d, two[j - 2] + 1)
            row.append(d)
        if min(row) > most:
            return most + 1
        two, one = one, row
    return one[-1]


class Names:
    """A list of card names, ready to search. Of names that fit as well, the earlier one goes first."""

    def __init__(self, names):
        self.rows = []                    # (name, its key, each face's key, its words)
        self.words: dict[str, list[int]] = {}
        for name in names:
            faces = [key(f) for f in name.split(" // ")]
            whole = " ".join(faces)
            words = whole.split()
            for w in set(words):
                self.words.setdefault(w, []).append(len(self.rows))
            self.rows.append((name, whole, faces, words))

    @staticmethod
    def _fit(whole, faces, words, q, asked, run) -> int:
        if whole == q:
            return 6
        if q in faces:
            return 5
        if any(f.startswith(q) for f in faces):
            return 4
        if f" {q}" in f" {whole}":
            return 3
        if len(asked) > 1:
            left = list(words)
            for w in asked:
                at = next((x for x in left if x == w), None) or next((x for x in left if x.startswith(w)), None)
                if at is None:
                    break
                left.remove(at)
            else:
                return 2
        if len(run) > 3 and any(f.replace(" ", "").startswith(run) for f in (whole, *faces[:1])):
            return 2
        return 1 if len(run) > 2 and run in whole.replace(" ", "") else 0

    def find(self, text: str) -> list[str]:
        """The names that fit the text, best first."""
        q = key(text)
        if not q:
            return []
        asked, run = q.split(), q.replace(" ", "")
        fits = [(self._fit(whole, faces, words, q, asked, run), name) for name, whole, faces, words in self.rows]
        return [name for _, name in sorted((f for f in fits if f[0]), key=lambda f: -f[0])]

    def close(self, text: str) -> list[str]:
        """The names with every word of the text in them, a typo or two forgiven, closest first."""
        asked = key(text).split()
        found: dict[int, int] | None = None
        for n, w in enumerate(asked):
            most, here = 0 if len(w) < 4 else 1 if len(w) < 8 else 2, {}
            for v, rows in self.words.items():
                if v.startswith(w):
                    d = 0
                elif len(w) == 3 and (sorted(w) == sorted(v) or len(v) == 4 and v[0] == w[0] and edits(w, v, 1) == 1):     # "teh", "rng"
                    d = 0
                elif not most or len(v) < len(w) - most:
                    continue
                else:
                    d = edits(w, v, most)
                    if d > most and n == len(asked) - 1 and len(v) > len(w):     # still typing this word
                        d = edits(w, v[:len(w)], most)
                if d <= most:
                    for i in rows:
                        if found is None or i in found:
                            here[i] = min(d, here.get(i, 9))
            found = here if found is None else {i: d + found[i] for i, d in here.items()}
        best = sorted((d, abs(len(self.rows[i][3]) - len(asked)), i) for i, d in (found or {}).items())
        return [self.rows[i][0] for _, _, i in best]
