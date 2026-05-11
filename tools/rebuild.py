#!/usr/bin/env python3
"""Build a PEP 503 simple index from GitHub release assets.

Reads ``manifest.toml`` for the list of source repos and writes the
index to ``./build/pypi/simple/``. Each project page links directly
to GitHub release asset download URLs — wheels are not rehosted.

Shells out to ``gh`` to list releases, so the environment must have
``GH_TOKEN`` (or ``GITHUB_TOKEN``) set; that's the default in GitHub
Actions. Any failed API call aborts the run so a partial index is
never published.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import tomllib
from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MANIFEST = ROOT / "manifest.toml"
BUILD = ROOT / "build"
SIMPLE = BUILD / "pypi" / "simple"


def normalize(name: str) -> str:
    """PEP 503 name normalization."""
    return re.sub(r"[-_.]+", "-", name).lower()


def project_name(filename: str) -> str | None:
    """Extract the project name from a wheel or sdist filename."""
    if filename.endswith(".whl"):
        # PEP 427: name-version-build-pythontag-abi-platform.whl
        # `name` has any `-` replaced with `_`.
        return filename.split("-", 1)[0]
    if filename.endswith(".tar.gz"):
        # Sdist: name-version.tar.gz (name also has `-` → `_`).
        m = re.match(r"^(.+)-\d.*\.tar\.gz$", filename)
        return m.group(1) if m else None
    return None


def gh_releases(repo: str) -> list[dict[str, object]]:
    out = subprocess.check_output(
        ["gh", "api", "--paginate", f"repos/{repo}/releases"],
        text=True,
    )
    # gh --paginate concatenates pages into a single JSON array.
    return json.loads(out)


def collect_assets(repo: str) -> list[dict[str, str]]:
    assets: list[dict[str, str]] = []
    for release in gh_releases(repo):
        for a in release.get("assets", []):
            name = a["name"]
            if name.endswith((".whl", ".tar.gz")):
                assets.append({"filename": name, "url": a["browser_download_url"]})
    return assets


def write_html(path: Path, body: str, title: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "<!DOCTYPE html>\n"
        '<html><head><meta name="pypi:repository-version" content="1.0">'
        f"<title>{escape(title)}</title></head>\n"
        f"<body>\n{body}\n</body></html>\n"
    )


def render_index() -> None:
    manifest = tomllib.loads(MANIFEST.read_text())
    projects: dict[str, list[dict[str, str]]] = {}

    for source in manifest.get("pypi", []):
        repo = source["repo"]
        print(f"  • {repo}", file=sys.stderr)
        for asset in collect_assets(repo):
            proj = project_name(asset["filename"])
            if not proj:
                print(f"    ! cannot parse project name from {asset['filename']}", file=sys.stderr)
                continue
            projects.setdefault(normalize(proj), []).append(asset)

    SIMPLE.mkdir(parents=True, exist_ok=True)

    root_links = "\n".join(
        f'  <a href="{escape(n)}/">{escape(n)}</a><br>' for n in sorted(projects)
    )
    write_html(SIMPLE / "index.html", root_links, "Clause-Logic PyPI index")

    for name, files in projects.items():
        body = "\n".join(
            f'  <a href="{escape(f["url"])}">{escape(f["filename"])}</a><br>'
            for f in sorted(files, key=lambda x: x["filename"])
        )
        write_html(SIMPLE / name / "index.html", body, name)

    print(f"\nWrote {len(projects)} projects to {SIMPLE}", file=sys.stderr)


if __name__ == "__main__":
    render_index()
