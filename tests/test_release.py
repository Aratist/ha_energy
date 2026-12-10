"""La version du manifeste doit avoir une section dans le CHANGELOG."""

import json
from pathlib import Path

ROOT = Path(__file__).parents[1]


def test_manifest_version_in_changelog():
    version = json.loads((ROOT / "custom_components/energy_manager/manifest.json").read_text())["version"]
    first = next(l for l in (ROOT / "CHANGELOG.md").read_text().splitlines() if l.startswith("## ["))
    assert first.startswith(f"## [{version}]"), f"CHANGELOG.md doit commencer par [{version}]"
