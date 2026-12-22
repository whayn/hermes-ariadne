"""The repository root is the Hermes plugin, so its pyproject must install nothing.

Hermes builds every enabled plugin that declares packages into one shared
environment for all profiles. A buildable member keeps its declared name, so a
second profile installing Ariadne would fail with duplicate workspace members,
and the package would be installed into Hermes's managed environment.
"""

import importlib.util
import json
import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NAME = "ariadne-memory"  # #104: `ariadne` is another community plugin's name


def test_release_version_is_aligned_across_user_visible_manifests():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    version = project["version"]
    spec = importlib.util.spec_from_file_location(
        "_ariadne_release_version_check", ROOT / "src" / "hermes_ariadne" / "__init__.py"
    )
    package = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(package)
    assert package.__version__ == version
    assert _manifest_value("version") == f'"{version}"'
    dashboard = json.loads((ROOT / "dashboard" / "manifest.json").read_text(encoding="utf-8"))
    assert dashboard["version"] == version


def test_root_pyproject_declares_nothing_for_hermes_to_install():
    document = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    project = document["project"]
    assert "build-system" not in document
    assert not project.get("dependencies")
    assert not any(project.get("optional-dependencies", {}).values())
    assert not any(document.get("dependency-groups", {}).values())
    uv = document.get("tool", {}).get("uv", {})
    assert uv.get("package") is not True and not uv.get("dev-dependencies")


def _manifest_value(key):
    match = re.search(rf"^{key}: (.+)$", (ROOT / "plugin.yaml").read_text(encoding="utf-8"), re.M)
    return match and match.group(1).strip()


def test_one_plugin_name_for_the_plugin_its_backend_and_desktop_half():
    """Hermes mounts the backend at /api/plugins/<dashboard name>/, and the desktop
    half's ctx.rest calls /api/plugins/<desktop id>/, so all of them must agree."""
    assert _manifest_value("name") == NAME
    dashboard = json.loads((ROOT / "dashboard" / "manifest.json").read_text(encoding="utf-8"))
    assert dashboard["name"] == NAME and dashboard["tab"]["path"] == f"/{NAME}"
    index = (ROOT / "dashboard" / "index.js").read_text(encoding="utf-8")
    assert f'register("{NAME}",' in index
    desktop = (ROOT / "desktop" / "plugin.js").read_text(encoding="utf-8")
    assert f"const ID = '{NAME}'" in desktop and f"const PATH = '/{NAME}'" in desktop


def test_catalog_text_names_uniichat_in_the_description_only():
    description = _manifest_value("description")
    assert "UniiChat" in description and "uniichat" not in NAME
    assert re.search(
        r"^tags: \[memory, context-engine, uniichat, summaries, import\]$",
        (ROOT / "plugin.yaml").read_text(encoding="utf-8"),
        re.M,
    )
