"""The desktop half (``desktop/plugin.js``): admission lint, SDK identifiers, source rules and a
render harness. The harness is a synthetic host (real React, fake SDK), not the Electron
renderer: it proves registrations and what is rendered for given backend answers."""

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "desktop" / "plugin.js"
HARNESS = ROOT / "tests" / "fixtures" / "desktop_plugin_harness.mjs"
SOURCE = PLUGIN.read_text(encoding="utf-8")

LINT = (
    "import json, sys\n"
    "from hermes_cli.plugin_validate_desktop import desktop_review_findings, desktop_surface_findings\n"
    "source = open(sys.argv[1], encoding='utf-8').read()\n"
    "print(json.dumps([desktop_surface_findings(source), desktop_review_findings(source)]))\n"
)


def hermes_source():
    source = os.environ.get("HERMES_SOURCE")
    if not source:
        pytest.skip("HERMES_SOURCE is not set")
    return Path(source)


def test_admission_lint_finds_nothing():
    """Hermes's own static admission lint (refusals and review cues) is clean."""
    source = hermes_source()
    python = os.environ.get("HERMES_PYTHON") or sys.executable
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    done = subprocess.run(
        [python, "-c", LINT, str(PLUGIN)],
        cwd=source,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert done.returncode == 0, done.stderr
    surface, review = json.loads(done.stdout.strip().splitlines()[-1])
    assert surface == [] and review == []


def exported_names(text):
    """Names an SDK source file exports (``export const x``, ``export { a, b as c }``)."""
    names = set(re.findall(r"^export\s+(?:const|function)\s+(\w+)", text, re.M))
    for block in re.findall(r"export\s+(?:type\s+)?\{([^}]*)\}", text):
        for part in block.split(","):
            part = re.sub(r"//.*", "", part).strip()
            if part and not part.startswith("type "):
                names.add(part.split(" as ")[-1].strip())
    return names


def test_every_imported_sdk_name_is_exported_by_the_installed_sdk():
    sdk = hermes_source() / "apps" / "desktop" / "src" / "sdk"
    if not (sdk / "index.ts").is_file():
        pytest.skip("the Hermes source has no desktop SDK")
    available = exported_names((sdk / "index.ts").read_text()) | exported_names(
        (sdk / "areas.ts").read_text()
    )
    found = re.search(r"import\s*\{([^}]*)\}\s*from\s*'@hermes/plugin-sdk'", SOURCE)
    assert found
    names = {n.strip() for n in found.group(1).split(",") if n.strip()}
    assert names and not names - available, sorted(names - available)


def test_the_plugin_only_uses_what_the_loader_resolves_and_no_hardcoded_styling():
    imports = re.findall(r"^import\b.*?from\s*'([^']+)'", SOURCE, re.M | re.S)
    assert sorted(imports) == ["@hermes/plugin-sdk", "react", "react/jsx-runtime"]
    for forbidden in (
        "dangerouslySetInnerHTML",
        "innerHTML",
        "MessageTextContent",
        "Streamdown",
        "eval(",
        "new Function",
        "document.",
        "window.",
        "fetch(",
        "XMLHttpRequest",
        "WebSocket",
        "localStorage",
    ):
        assert forbidden not in SOURCE, forbidden
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b|\brgba?\(|\bhsla?\(|\boklch\(", SOURCE)
    assert "export default" in SOURCE and "register(ctx)" in SOURCE


def react_dir():
    path = os.environ.get("ARIADNE_REACT_DIR")
    if not path or not (Path(path) / "react" / "package.json").is_file():
        pytest.skip("ARIADNE_REACT_DIR does not point to a node_modules with react")
    if not (Path(path) / "react-dom" / "package.json").is_file():
        pytest.skip("ARIADNE_REACT_DIR has no react-dom")
    return str(path)


def test_render_harness_passes():
    """Registrations, chip, page, tree, search, directive and notification under node."""
    directory = react_dir()
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    done = subprocess.run(
        [node, str(HARNESS)],
        env={**os.environ, "ARIADNE_REACT_DIR": directory},
        capture_output=True,
        text=True,
        timeout=180,
    )
    report = done.stdout + done.stderr
    assert done.returncode == 0, report
    assert re.search(r"^ℹ fail 0$", report, re.M), report
    assert not re.search(r"^ℹ pass 0$", report, re.M), report
