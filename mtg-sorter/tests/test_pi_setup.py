"""The Pi's setup script (deploy/setup.sh), which also runs as `mtg repair`. Its steps need a
real Pi, so only the parts that decide something are played here, against a stand-in for the
Pi's own tools."""

import os
import stat
import subprocess
from pathlib import Path

SETUP = Path(__file__).resolve().parent.parent / "deploy" / "setup.sh"

# What `rpicam-hello --list-cameras` says with a Camera Module 3 plugged in. Like the real
# tool, it sends each line as it writes it and has more to say after the camera's name.
CAMERA_THERE = """#!/bin/bash
echo "Available cameras"
echo "-----------------"
echo "0 : imx708 [4608x2592 10-bit RGGB] (/base/axi/pcie@120000/rp1/i2c@88000/imx708@1a)"
sleep 0.3
echo "    Modes: 'SRGGB10_CSI2P' : 1536x864 [120.13 fps - (768, 432)/3072x1728 crop]"
echo "                             2304x1296 [56.03 fps - (0, 0)/4608x2592 crop]"
echo "                             4608x2592 [14.35 fps - (0, 0)/4608x2592 crop]"
"""
NO_CAMERA = """#!/bin/bash
echo "No cameras available!"
"""


def ask(tmp_path, question, **tools):
    """Runs one of the script's own helpers the way the script would, with stand-ins for the
    Pi's tools first on the path. Everything up to the line that starts the setup is loaded,
    so the helper and its settings (stop on any failure) are the real ones."""
    lines = SETUP.read_text().splitlines()
    helpers = tmp_path / "helpers.sh"
    helpers.write_text("\n".join(lines[:lines.index('main "$@"')]) + "\n")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    for name, script in tools.items():
        tool = bin_dir / name.replace("_", "-")
        tool.write_text(script)
        tool.chmod(tool.stat().st_mode | stat.S_IXUSR)
    env = dict(os.environ, PATH=f"{bin_dir}:{os.environ['PATH']}")
    run = subprocess.run(["bash", "-c", f'source "{helpers}"; if {question}; then echo yes; else echo no; fi'],
                         env=env, capture_output=True, text=True, timeout=30)
    assert run.returncode == 0, run.stderr
    return run.stdout.strip()


def test_the_script_is_sound():
    assert subprocess.run(["bash", "-n", str(SETUP)]).returncode == 0


def test_a_camera_that_is_there_is_seen(tmp_path):
    """Or the setup would rewrite the Pi's camera settings and ask for a reboot for nothing,
    and every repair after that would say to check the ribbon cable."""
    assert ask(tmp_path, "camera_seen", rpicam_hello=CAMERA_THERE) == "yes"


def test_no_camera_is_not_seen(tmp_path):
    assert ask(tmp_path, "camera_seen", rpicam_hello=NO_CAMERA) == "no"


def test_a_pi_without_the_camera_tool_sees_no_camera(tmp_path):
    assert ask(tmp_path, "camera_seen", rpicam_hello="#!/bin/bash\nexit 127\n") == "no"
