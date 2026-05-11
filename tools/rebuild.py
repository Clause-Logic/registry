#!/usr/bin/env python3
"""Build a PEP 503 simple index from GitHub release assets + PyPI history.

Reads ``manifest.toml`` and emits ``./build/pypi/simple/``. Two sources:

1. ``[[pypi]]`` entries name source repos — every ``.whl`` / ``.tar.gz``
   attached to a GitHub release of that repo is indexed, pointing at
   the release asset's ``browser_download_url``.
2. ``mirror = [...]`` names packages whose PyPI history should also
   appear in the index — PyPI's JSON API is queried and every file
   from every release is indexed, pointing at PyPI's stable wheel
   URL with a ``#sha256=`` fragment so clients verify integrity.

When the same filename appears in both sources, the GH release URL
wins (it's under our control).

Shells out to ``gh`` for the GH API; uses urllib for PyPI. Any
failure in the GH path aborts the run; missing PyPI packages
(404) are skipped with a warning so the index still publishes.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import tomllib
import urllib.error
import urllib.request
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


def collect_gh_assets(repo: str) -> list[dict[str, str]]:
    assets: list[dict[str, str]] = []
    for release in gh_releases(repo):
        for a in release.get("assets", []):
            name = a["name"]
            if name.endswith((".whl", ".tar.gz")):
                assets.append({"filename": name, "url": a["browser_download_url"]})
    return assets


def collect_pypi_files(package: str) -> list[dict[str, str]]:
    """Return every wheel/sdist for `package` from PyPI's JSON API."""
    url = f"https://pypi.org/pypi/{package}/json"
    try:
        with urllib.request.urlopen(url, timeout=15) as resp:
            data = json.load(resp)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            print(f"    ! {package} not on PyPI yet — skipping mirror", file=sys.stderr)
            return []
        raise

    files: list[dict[str, str]] = []
    for version_files in data.get("releases", {}).values():
        for f in version_files:
            if f.get("packagetype") not in ("bdist_wheel", "sdist"):
                continue
            sha256 = (f.get("digests") or {}).get("sha256", "")
            file_url = f["url"] + (f"#sha256={sha256}" if sha256 else "")
            files.append({"filename": f["filename"], "url": file_url})
    return files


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

    # projects[normalized_name] is a dict keyed by filename so we
    # dedupe across sources. GH releases are processed first so they
    # win on filename conflicts with PyPI mirror entries.
    projects: dict[str, dict[str, dict[str, str]]] = {}

    def add(asset: dict[str, str]) -> None:
        proj = project_name(asset["filename"])
        if not proj:
            print(f"    ! cannot parse project name from {asset['filename']}", file=sys.stderr)
            return
        projects.setdefault(normalize(proj), {}).setdefault(asset["filename"], asset)

    print("GitHub release sources:", file=sys.stderr)
    for source in manifest.get("pypi", []):
        repo = source["repo"]
        print(f"  • {repo}", file=sys.stderr)
        for asset in collect_gh_assets(repo):
            add(asset)

    print("\nPyPI mirror sources:", file=sys.stderr)
    for package in manifest.get("mirror", []):
        print(f"  • {package}", file=sys.stderr)
        for asset in collect_pypi_files(package):
            add(asset)

    SIMPLE.mkdir(parents=True, exist_ok=True)

    root_links = "\n".join(
        f'  <a href="{escape(n)}/">{escape(n)}</a><br>' for n in sorted(projects)
    )
    write_html(SIMPLE / "index.html", root_links, "Clause-Logic PyPI index")

    for name, files in projects.items():
        body = "\n".join(
            f'  <a href="{escape(f["url"])}">{escape(f["filename"])}</a><br>'
            for f in sorted(files.values(), key=lambda x: x["filename"])
        )
        write_html(SIMPLE / name / "index.html", body, name)

    total_files = sum(len(f) for f in projects.values())
    print(
        f"\nWrote {len(projects)} projects, {total_files} files to {SIMPLE}",
        file=sys.stderr,
    )


if __name__ == "__main__":
    render_index()
