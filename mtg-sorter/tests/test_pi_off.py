"""With the sorter's Pi switched off, every page of the site still answers in words, never "error 500"."""
import re

import requests

from app import Scanner, create_app
from mtgscanner import config
from test_scanner import db  # noqa: F401  (db is a fixture)


def test_no_look_at_the_machine_ends_in_a_crash(db, tmp_path, monkeypatch):  # noqa: F811
    def off(self, method, url, **more):
        raise requests.ConnectTimeout("the Pi is off")
    monkeypatch.setattr(requests.Session, "request", off)
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setenv("MTG_MACHINE_URL", "http://10.255.0.9:5000")
    sortr = create_app(Scanner(db, None, source=None))
    sortr.config["PROPAGATE_EXCEPTIONS"] = False
    client, asked, crashed = sortr.test_client(), 0, []
    for rule in sortr.url_map.iter_rules():
        if "GET" in rule.methods and re.match(r"/(api/)?(machine|lights|health)", rule.rule) and not rule.arguments and ".mjpg" not in rule.rule:
            asked += 1
            if client.get(rule.rule).status_code == 500:
                crashed.append(rule.rule)
    assert asked > 20 and crashed == []
