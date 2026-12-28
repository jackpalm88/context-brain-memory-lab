"""Keep current MCP counts consistent with the registry.

The independent capability manifest and in-process FastMCP listings are checked by
the manifest and transport tests. Dated reports retain their original counts.
"""
import re
from pathlib import Path

import pytest

from memory_lab.mcp.tools import APPROVED_TOOLS

pytestmark = [pytest.mark.unit, pytest.mark.public_safe]

REPO = Path(__file__).resolve().parents[2]

# These locations publish a count. Keep checking that each claim exists.
CLAIMS = [
    ("docs/CAPABILITIES.md", r"(\d+) MCP tools are registered", "MCP surface bullet"),
    ("docs/CAPABILITIES.md", r"all (\d+) MCP tools ship useful descriptions", "MCP ergonomics bullet"),
    (".claude/skills/opencb-memory/SKILL.md", r"memory_lab\.mcp\.server` — (\d+) tools", "skill connection line"),
    ("README.md", r"(\d+) tools over stdio or", "README feature line"),
    ("docs/MCP.md", r"(\d+) MCP tools", "MCP setup"),
    ("docs/INSTALL.md", r"(\d+) tools over stdio", "install guide"),
    ("docs/GPT_ACTIONS.md", r"(\d+) MCP tools", "GPT Actions guide"),
    ("openapi/context-brain-actions.public.openapi.yaml", r"MCP alternative:.*?(\d+) tools", "Actions description"),
    ("scripts/seed_demo.sh", r"a (\d+)-tool MCP surface", "seed demo surface phrase"),
    ("scripts/seed_demo.sh", r"exposes (?:exactly |its |all )?(\d+) (?:MCP )?tools", "seed demo exposes phrases"),
    ("scripts/seed_demo.sh", r"MCP tool surface \((\d+) tools\)", "seed demo title phrase"),
]


@pytest.mark.parametrize("relpath,pattern,label", CLAIMS, ids=[c[2] for c in CLAIMS])
def test_documented_tool_count_matches_registry(relpath, pattern, label):
    text = (REPO / relpath).read_text(encoding="utf-8")
    counts = [int(m) for m in re.findall(pattern, text, flags=re.MULTILINE)]
    assert counts, f"{relpath}: review the changed wording for {label!r}"
    assert set(counts) == {len(APPROVED_TOOLS)}, (
        f"{relpath}: {label} states {counts}, registry has {len(APPROVED_TOOLS)}"
    )


def test_no_stale_tool_claims_in_current_state_files():
    # Also catch new or repeated claims, including in otherwise count-free files.
    claims = re.compile(
        r"\b(\d+)(?=-tool MCP| (?:approved |MCP )?tools?\b| tool registrations\b)"
        r"|\bAPPROVED_TOOLS has (\d+) entries\b"
        r"|\b(\d+)/(\d+) (?:approved |MCP )*tools?\b",
        re.IGNORECASE,
    )
    paths = {path for path, _, _ in CLAIMS} | {
        "memory_lab/mcp/http_server.py", "memory_lab/mcp/server.py",
        "scripts/install_smoke.sh", "scripts/install_smoke_app.py",
    }
    offenders = []
    for path in sorted(paths):
        for number, line in enumerate((REPO / path).read_text(encoding="utf-8").splitlines(), 1):
            for match in claims.finditer(line):
                if any(int(n) != len(APPROVED_TOOLS) for n in match.groups() if n):
                    offenders.append(f"{path}:{number}: {line.strip()}")
    assert not offenders, f"Stale tool counts: {offenders}"
