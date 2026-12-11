import re
import tomllib
from pathlib import Path

import personal_claude_assistant

ROOT = Path(__file__).resolve().parent.parent


def test_one_version_everywhere() -> None:
    version = (ROOT / "VERSION").read_text().strip()
    assert re.fullmatch(r"\d+\.\d+\.\d+", version)
    py = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
    gradle = (ROOT / "android/app/build.gradle.kts").read_text()
    assert 'File(rootDir, "../VERSION")' in gradle, "versionName must read the VERSION file"
    assert not re.search(r'versionName\s*=\s*"', gradle), "no hard-coded versionName"
    assert py == version, "pyproject.toml version differs from VERSION"
    assert personal_claude_assistant.__version__ == version
