"""The Pi's updates wait while a sort run is going (deploy/update-docker.sh, update.sh and
sort-running.sh), played with stand-ins for docker, systemctl and the app's answer."""

import os
import subprocess
from pathlib import Path

import pytest

DEPLOY = Path(__file__).resolve().parent.parent / "deploy"

RUNNING = '{"running": true, "cards": []}'
PAUSED = '{"running": true, "cards": [], "waiting": {"kind": "full"}}'
IDLE = '{"running": false, "cards": [{"n": 1, "name": "running"}]}'


class Pi:
    def __init__(self, tmp):
        self.tmp, self.log, self.answer = tmp, tmp / "log", tmp / "answer"
        self.log.write_text("")
        deploy = tmp / "repo" / "mtg-sorter" / "deploy"
        deploy.mkdir(parents=True)
        for name in ("update.sh", "update-docker.sh", "sort-running.sh"):
            text = (DEPLOY / name).read_text()
            text = text.replace("REPO=/home/nic/HomeLab", f"REPO={tmp}/repo").replace("/run/mtg", f"{tmp}/mtg")
            text = text.replace("/etc/mtg-sorter/docker", f"{tmp}/docker-on")
            (deploy / name).write_text(text)
        (deploy / "install.sh").write_text(f"echo install >> {self.log}\n")
        (deploy / "follow-main.sh").write_text(f"echo follow >> {self.log}\n")
        self.bin = tmp / "bin"
        self.bin.mkdir()
        self.tool("runuser", 'shift 3; exec "$@"')
        self.tool("sleep", "exit 0")
        self.tool("git", "exit 0")
        self.tool("systemctl", f'echo "systemctl $*" >> {self.log}')
        self.tool("curl", f'[[ "$*" == */api/machine/sort ]] || exit 0; [ -e {self.answer} ] || exit 7; cat {self.answer}')
        self.pull()

    def tool(self, name, body):
        (self.bin / name).write_text("#!/bin/bash\n" + body + "\n")
        (self.bin / name).chmod(0o755)

    def pull(self, then=""):
        """docker: the newest image is always newer than the one that runs."""
        self.tool("docker", f"""echo "docker $1" >> {self.log}
case "$*" in
    pull*) {then or ":"} ;;
    *.Id*mtg-sorter:run) echo old ;;
    *.Id*) echo new ;;
esac""")

    def update(self, script="update-docker.sh"):
        done = subprocess.run(["bash", str(self.tmp / "repo/mtg-sorter/deploy" / script)], capture_output=True,
                              text=True, timeout=30, env=dict(os.environ, PATH=f"{self.bin}:{os.environ['PATH']}"))
        return done, self.log.read_text()


@pytest.fixture
def pi(tmp_path):
    return Pi(tmp_path)


@pytest.mark.parametrize("answer", [RUNNING, PAUSED])
def test_an_update_leaves_a_sort_run_alone(pi, answer):
    pi.answer.write_text(answer)
    done, log = pi.update()
    assert done.returncode == 0 and "sort run is going" in done.stdout
    assert log == ""      # nothing downloaded, installed or restarted


@pytest.mark.parametrize("answer", [IDLE, "", "<html>broken</html>", "[]", '{"error": "x"}', None])
def test_an_update_goes_in_with_no_run_or_an_app_that_makes_no_sense(pi, answer):
    if answer is not None:
        pi.answer.write_text(answer)
    done, log = pi.update()
    assert done.returncode == 0, done.stderr
    assert "docker tag" in log and "systemctl restart mtg-sorter" in log


def test_a_run_started_during_the_download_is_left_alone(pi):
    pi.answer.write_text(IDLE)
    pi.pull(then=f"echo '{RUNNING}' > {pi.answer}")
    done, log = pi.update()
    assert done.returncode == 0 and "once the run is done" in done.stdout
    assert "docker pull" in log and "docker tag" not in log and "restart" not in log
    pi.answer.write_text(IDLE)      # the run ends: the next look puts the image in
    pi.pull()
    assert "systemctl restart mtg-sorter" in pi.update()[1]


@pytest.mark.parametrize("flag", ["mtg-sorter-retry-update", "mtg-sorter-force-update"])
def test_update_now_does_not_wait(pi, flag):
    pi.answer.write_text(RUNNING)
    (pi.tmp / flag).touch()
    assert "systemctl restart mtg-sorter" in pi.update()[1]


def test_the_update_without_docker_waits_too(pi):
    pi.answer.write_text(RUNNING)
    done, log = pi.update("update.sh")
    assert done.returncode == 0 and "sort run is going" in done.stdout and log == ""


def test_the_docker_hand_over_still_waits(pi):
    (pi.tmp / "docker-on").touch()
    pi.answer.write_text(RUNNING)
    done, log = pi.update("update.sh")
    assert "sort run is going" in done.stdout and log == ""
