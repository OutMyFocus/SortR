"""The Pi's copy of the repo follows main (deploy/follow-main.sh), also when main's history
was written again. Edits and commits made on the Pi are never thrown away."""

import os
import subprocess
from pathlib import Path

import pytest

DEPLOY = Path(__file__).resolve().parent.parent / "deploy"
ENV = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
       "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
       "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"}


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], env=ENV, check=True, capture_output=True, text=True).stdout.strip()


def commit(repo, text, *more):
    (repo / "file.txt").write_text(text)
    git(repo, "add", "file.txt")
    git(repo, "commit", "-q", "-m", text, *more)


def follow(pi):
    git(pi, "fetch", "-q", "origin", "main")
    return subprocess.run(["bash", str(DEPLOY / "follow-main.sh"), str(pi)], env=ENV, capture_output=True, text=True).returncode


@pytest.fixture
def repos(tmp_path):
    """GitHub's main, and a Pi that has updated from it before."""
    hub, pi = tmp_path / "hub", tmp_path / "pi"
    subprocess.run(["git", "init", "-q", "-b", "main", str(hub)], env=ENV, check=True)
    commit(hub, "one")
    subprocess.run(["git", "clone", "-q", str(hub), str(pi)], env=ENV, check=True)
    commit(hub, "two")
    assert follow(pi) == 0
    return hub, pi


def test_new_commits_are_followed(repos):
    hub, pi = repos
    commit(hub, "three")
    assert follow(pi) == 0
    assert git(pi, "rev-parse", "HEAD") == git(hub, "rev-parse", "HEAD")


def test_a_main_that_was_written_again_is_followed(repos):
    hub, pi = repos
    commit(hub, "two, written again", "--amend")
    assert follow(pi) == 0
    assert git(pi, "rev-parse", "HEAD") == git(hub, "rev-parse", "HEAD")
    assert (pi / "file.txt").read_text() == "two, written again"


def test_a_commit_made_on_the_pi_is_kept(repos):
    hub, pi = repos
    commit(pi, "made on the pi")
    mine = git(pi, "rev-parse", "HEAD")
    commit(hub, "two, written again", "--amend")
    assert follow(pi) != 0
    assert git(pi, "rev-parse", "HEAD") == mine


def test_an_edit_made_on_the_pi_is_kept(repos):
    hub, pi = repos
    (pi / "file.txt").write_text("edited on the pi")
    commit(hub, "two, written again", "--amend")
    assert follow(pi) != 0
    assert (pi / "file.txt").read_text() == "edited on the pi"


@pytest.mark.parametrize("script", ["update.sh", "update-docker.sh", "setup.sh"])
def test_every_script_that_updates_the_pi_uses_it(script):
    text = (DEPLOY / script).read_text()
    assert "follow-main.sh" in text and "--ff-only" not in text
