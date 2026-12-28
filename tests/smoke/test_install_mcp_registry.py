"""Run the installation checks in isolation so their fake adapters stay local."""
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = [pytest.mark.smoke, pytest.mark.public_safe]
REPO = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize(
    "change,expected",
    [
        ("", "PASS"),
        ("del tools['query_memory']", "FAIL"),
        ("tools['unexpected'] = tools['query_memory']", "FAIL"),
        ("tools['unexpected'] = tools.pop('query_memory')", "FAIL"),
        ("tools['query_memory'] = None", "FAIL"),
    ],
    ids=["as-shipped", "missing", "extra", "renamed", "not-callable"],
)
def test_install_smoke_validates_registry(change, expected):
    code = (
        "from memory_lab.mcp.tools import APPROVED_TOOLS as tools\n"
        f"{change}\n"
        "from scripts.install_smoke_app import run_smoke\n"
        "raise SystemExit(0 if run_smoke() else 1)\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", code], cwd=REPO, capture_output=True, text=True, timeout=30
    )
    log = result.stdout + result.stderr
    assert result.returncode == (0 if expected == "PASS" else 1), log
    assert f"{expected}  SM-8 " in result.stdout, log
    assert result.stdout.count("FAIL  SM-") == (0 if expected == "PASS" else 1), log
