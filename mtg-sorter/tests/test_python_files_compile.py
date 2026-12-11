"""Every Python file in the project parses, including the hardware build scripts that no
other test imports. A merge that keeps both sides of a conflict can leave a script that
doesn't even start (make_small_projects.py lost a closing bracket that way)."""

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
FILES = sorted(p for p in ROOT.rglob("*.py") if not {".venv", "venv", "__pycache__"} & set(p.parts))


@pytest.mark.parametrize("path", FILES, ids=[str(p.relative_to(ROOT)) for p in FILES])
def test_python_file_parses(path):
    compile(path.read_text(encoding="utf-8"), str(path), "exec")
