"""Check the development port bindings and the real Bash/jq verdict offline."""
import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
pytestmark = [pytest.mark.smoke, pytest.mark.public_safe]


def test_compose_publishes_only_loopback_ports():
    services = yaml.safe_load((ROOT / "docker-compose.yml").read_text())["services"]
    published = {name: spec["ports"] for name, spec in services.items() if spec.get("ports")}
    assert published == {
        "postgres": ["127.0.0.1:${CBML_PG_PORT:-5433}:5432"],
        "api": ["127.0.0.1:${CBML_API_PORT:-8088}:8000"],
    }


@pytest.mark.skipif(not shutil.which("bash") or not shutil.which("jq"), reason="DX-1 requires bash and jq")
@pytest.mark.parametrize(
    "reply,expected",
    [
        ('{"results":[{"content_id":"other"},{"content_id":"saved"}]}', 0),
        ('{"results":[{"content_id":"other"}]}', 1),
        ('{"results":[]}', 1),
        ('{"results":[{}]}', 1),
        ('{"results":{"a":{"content_id":"saved"}}}', 1),
        ('', 1),
        ('invalid-json', 1),
        ('{} {"results":[{"content_id":"saved"}]}', 1),
    ],
    ids=["exact-second", "unrelated", "empty", "no-id", "wrong-shape", "no-body", "malformed", "multiple"],
)
def test_quickstart_requires_saved_content_id(tmp_path, reply, expected):
    # Only replace curl. The script must parse the responses and set its own exit code.
    curl = tmp_path / "curl"
    curl.write_text("""#!/usr/bin/env bash
case "$*" in
    */health*) echo '{"status":"ok"}' ;;
    */v1/content*) echo '{"persisted":true,"content_id":"saved"}' ;;
    */v1/retrieval/search*) printf '%s' "$SEARCH_REPLY" ;;
    */v1/hubs*) echo '[]' ;;
    *) exit 22 ;;
esac
""")
    curl.chmod(0o755)
    result = subprocess.run(
        ["bash", "scripts/dx1_quickstart_smoke.sh"],
        cwd=ROOT,
        env={"PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}", "SEARCH_REPLY": reply},
        text=True, capture_output=True, timeout=10,
    )
    assert result.returncode == expected, result.stdout + result.stderr
    assert "save persisted=true content_id=saved" in result.stdout
    assert ("RESULT: FAIL" if expected else "RESULT: PASS") in result.stdout
