"""The sorter keeps a record of every sort run (run_log.py)."""

import json

import numpy as np

from mtgscanner import config, run_log


def test_a_run_is_kept_with_its_cards_and_the_pictures_of_unread_cards(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    rec = run_log.RunLog(1_800_000_000.0, "abc1234")
    cards = [{"n": 1, "status": "saved", "name": "Island", "seconds": 12.0, "_private": object()},
             {"n": 2, "status": "unknown", "seconds": 17.0}]
    rec.picture(2, b"\xff\xd8marked", np.zeros((40, 30, 3), np.uint8))
    rec.picture(3, None, None)                                   # nothing to keep: nothing written
    state = {"running": True, "started_at": 1_800_000_000.0, "cards": cards, "done": None, "waiting": {"n": 2}}
    rec.write(state)                                             # too few cards since the last write
    assert not (rec.path / "run.json").exists()
    rec.write(state | {"running": False, "done": "stopped"}, final=True)
    kept = run_log.read(rec.id)
    assert kept["version"] == "abc1234" and kept["done"] == "stopped" and "waiting" not in kept
    assert [c["n"] for c in kept["cards"]] == [1, 2] and "_private" not in kept["cards"][0]
    assert kept["pictures"] == ["2-raw.jpg", "2.jpg"]
    assert run_log.picture(rec.id, "2.jpg") == b"\xff\xd8marked"
    assert run_log.picture(rec.id, "2-raw.jpg")[:2] == b"\xff\xd8"
    listed = run_log.runs()
    assert len(listed) == 1 and (listed[0]["cards"], listed[0]["saved"], listed[0]["unread"]) == (2, 1, 1)
    # only names of this shape are ever read from the folder
    assert run_log.picture(rec.id, "../run.json") is None and run_log.picture("../x", "2.jpg") is None
    assert run_log.read("../../etc") is None and run_log.read("20990101-000000") is None


def test_run_json_is_written_every_few_cards_and_old_runs_are_dropped(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "SORT_RUNS_KEPT", 2)
    rec = run_log.RunLog(1_800_000_000.0)
    cards = [{"n": i, "status": "saved"} for i in range(1, run_log.WRITE_EVERY + 1)]
    rec.write({"running": True, "cards": cards})
    assert len(json.loads((rec.path / "run.json").read_text())["cards"]) == run_log.WRITE_EVERY
    for hour in (1, 2, 3):
        run_log.RunLog(1_800_000_000.0 + 3600 * hour).write({"cards": []}, final=True)
    assert len(list(run_log.folder().iterdir())) == 2 and not rec.path.exists()


def test_a_sort_run_records_itself(tmp_path, monkeypatch):
    from mtgscanner.sort_run import SortRun
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)

    class Scanner:
        _seen = np.zeros((40, 30, 3), np.uint8)

        def unread_picture(self):
            return b"\xff\xd8marked"
    run = SortRun(None, Scanner(), None)
    run.record = run._new_record(1_800_000_000.0)
    card = {"n": 4, "status": "unknown"}
    run.state["cards"].append(card)
    run._keep_picture(card)
    monkeypatch.setattr(run, "status", lambda: dict(run.state))
    run._record(final=True)
    kept = run_log.read(run.record.id)
    assert kept["pictures"] == ["4-raw.jpg", "4.jpg"] and kept["cards"][0]["picture"] is True
    monkeypatch.setattr(config, "SORT_RUNS_KEPT", 0)
    assert run._new_record(1_800_000_000.0) is None


def test_how_crooked_a_card_lies_is_measured_from_its_outline():
    """Nic, 2026-12-16: crooked cards don't fall through the floor door."""
    import math
    import threading
    from types import SimpleNamespace
    from mtgscanner.sort_run import SortRun
    run = SortRun(None, SimpleNamespace(lock=threading.Lock()), None)

    def lying(degrees):
        a = math.radians(degrees)
        rot = np.array([[math.cos(a), -math.sin(a)], [math.sin(a), math.cos(a)]])
        box = np.array([[0, 0], [63, 0], [63, 88], [0, 88]], float) - (31.5, 44)
        return SimpleNamespace(corners=box @ rot.T + (300, 400))
    assert run._tilt(lying(0)) == 0.0
    assert run._tilt(lying(12)) == 12.0 and run._tilt(lying(-12)) == 12.0
    assert run._tilt(lying(90)) == 0.0 and run._tilt(lying(80)) == 10.0
    assert run._tilt(None) is None and run._tilt(SimpleNamespace(corners=None)) is None


def test_how_far_to_one_side_a_card_lies_is_measured_against_where_cards_lie():
    import threading
    from types import SimpleNamespace
    from mtgscanner.sort_run import SortRun
    spot = [[0.2, 0.3], [0.8, 0.3], [0.8, 0.7], [0.2, 0.7]]       # middle x 0.5 of 1000 px = 500
    scanner = SimpleNamespace(lock=threading.Lock(), card_spot=spot, frame_size=(1000, 2000))
    run = SortRun(None, scanner, None)
    card = lambda x0: SimpleNamespace(corners=np.array([[x0, 600], [x0 + 400, 600], [x0 + 400, 1160], [x0, 1160]], float))
    assert run._aside(card(300)) == 0.0                 # middle 500: where cards lie
    assert run._aside(card(380)) == 0.2                 # 80 px of a 400 px wide card to the right
    assert run._aside(card(260)) == -0.1
    assert run._aside(card(300), axis=1) == -0.3        # middle y 880 against 1000: 120 px up the picture
    scanner.card_spot = None
    assert run._aside(card(300)) is None


def test_the_scanner_says_whether_the_card_has_left_the_module(monkeypatch):
    """Nic, 2026-12-16: a crooked card caught in the floor door was counted as sorted (the
    gate sensor sees one spot only, and the machine's own camera check needs Camera calibrate)."""
    import threading
    from types import SimpleNamespace
    import app
    from mtgscanner.sort_run import SortRun
    from mtgscanner.vision import bare_look
    bare = np.full((960, 540, 3), 20, np.uint8)
    with_card = bare.copy()
    with_card[300:700, 150:400] = 200
    spot = np.array([[0.25, 0.3], [0.75, 0.3], [0.75, 0.75], [0.25, 0.75]], np.float32)
    now = {"frame": bare}
    scanner = SimpleNamespace(bare_bed=bare_look(bare), card_spot=spot, _fresh_seen=lambda: now["frame"])
    scanner._spot_rect = lambda frame: app.Scanner._spot_rect(scanner, frame)
    scanner.card_left_share = lambda: app.Scanner.card_left_share(scanner)
    assert app.Scanner.card_gone(scanner) is True
    now["frame"] = with_card
    assert app.Scanner.card_gone(scanner) is False
    scanner.bare_bed = None
    assert app.Scanner.card_gone(scanner) is None            # no bare picture: can't say
    # the run asks the scanner when the machine can't say, and takes the machine's word when it can
    monkeypatch.setattr(config, "CARD_GONE_SETTLE", 0.0)
    asked = []
    looker = SimpleNamespace(lock=threading.Lock(), card_left_share=lambda: asked.append(1) or 0.6)
    # not even measured unless switched on: it stopped a run on a card that had dropped
    # (2026-12-16), and the look held every card up for a second (2026-12-25)
    run = SortRun(None, looker, SimpleNamespace(module_empty=lambda before: None))
    row = {"n": 1}
    assert run._module_empty(None, row) is None and "left_share" not in row and asked == []
    monkeypatch.setattr(config, "SORT_CHECK_CARD_GONE", True)
    assert run._module_empty(None, row) is False and row["left_share"] == 0.6 and asked == [1]
    run = SortRun(None, looker, SimpleNamespace(module_empty=lambda before: True))
    assert run._module_empty(object()) is True and asked == [1]      # the machine's own word stands


def test_the_camera_overrules_a_gate_that_reads_a_card_over_the_bare_bed():
    """Nic, 2026-12-16: "it says card is still on the module" with the bed clear: gate 1's
    sensor read a card that had gone, the flap tipped again on nothing and runs stopped.
    With the bed shown bare by hand (Bed is empty), the camera's word that nothing lies there
    wins; without it, or with something lying there, the gate's word stands."""
    import threading
    from types import SimpleNamespace
    from mtgscanner.sort_run import SortRun
    share = {"now": 0.01}
    looker = SimpleNamespace(lock=threading.Lock(), pinned=lambda: object(), card_left_share=lambda: share["now"])
    run = SortRun(None, looker, SimpleNamespace())
    row = {"n": 1}
    assert run._camera_sees_bare(row) is True and row["left_share"] == 0.01
    share["now"] = 0.4                                        # a card is lying there
    assert run._camera_sees_bare(row) is False and row["left_share"] == 0.4
    share["now"] = None                                       # no picture
    assert run._camera_sees_bare(row) is False
    share["now"] = 0.01
    looker.pinned = lambda: None                              # Bed is empty never pressed
    assert run._camera_sees_bare(row) is False
    assert SortRun(None, SimpleNamespace(lock=threading.Lock()), SimpleNamespace())._camera_sees_bare(row) is False
