"""Resolves (downloading on first use if needed) and execs the real
cloudcosttree CLI binary -- this package is a thin pip-installable wrapper
around the Go binary published at github.com/rulssss/cloudcosttree/releases,
not a reimplementation. Mirrors the same "resolve or download" pattern the
VS Code extension's binaryInstaller.ts already uses, simplified: no
background update-checking here -- `pip install --upgrade cloudcosttree`
bumping __version__ is what triggers a fresh binary download, matching
ordinary pip upgrade semantics instead of a bespoke self-updater.
"""

from __future__ import annotations

import platform
import re
import shutil
import stat
import subprocess
import sys
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from . import __version__

RELEASES_REPO = "rulssss/cloudcosttree"

# Same platform/arch -> release-asset-name convention install.sh and the
# VS Code extension's binaryInstaller.ts both already use.
_OS_NAMES = {"Darwin": "darwin", "Linux": "linux", "Windows": "windows"}
_ARCH_NAMES = {
    "x86_64": "amd64",
    "amd64": "amd64",
    "AMD64": "amd64",
    "arm64": "arm64",
    "aarch64": "arm64",
    "ARM64": "arm64",
}


def _release_asset_name() -> str:
    os_name = _OS_NAMES.get(platform.system())
    arch_name = _ARCH_NAMES.get(platform.machine())
    if not os_name or not arch_name:
        raise RuntimeError(
            f"cloudcosttree has no prebuilt binary for {platform.system()}/{platform.machine()}. "
            f"Install it manually: see https://github.com/{RELEASES_REPO}#readme"
        )
    ext = ".exe" if os_name == "windows" else ""
    return f"cloudcosttree-{os_name}-{arch_name}{ext}"


def _home_dir() -> Path:
    # Matches pkg/cost/catalog.go's homeCatalogDir() convention exactly
    # (~/.cloudcosttree) -- the same directory the Go binary itself already
    # falls back to for prices.json, so a pip-installed and a
    # brew/install.sh-installed cloudcosttree on the same machine share
    # one cache location instead of each keeping a separate copy.
    return Path.home() / ".cloudcosttree"


def _binary_path() -> Path:
    asset = _release_asset_name()
    ext = ".exe" if asset.endswith(".exe") else ""
    # Version-suffixed filename: upgrading the pip package (which bumps
    # __version__) naturally points at a not-yet-downloaded path, so there's
    # no separate metadata file to track "is this stale" -- the filename
    # itself answers that.
    return _home_dir() / "bin" / f"cloudcosttree-{__version__}{ext}"


def _download(url: str, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".download")
    try:
        with urllib.request.urlopen(url) as resp, open(tmp, "wb") as f:
            shutil.copyfileobj(resp, f)
    except Exception as err:
        tmp.unlink(missing_ok=True)
        raise RuntimeError(
            f"could not download {url} ({err}). Check your network connection, "
            f"or install cloudcosttree manually: https://github.com/{RELEASES_REPO}#readme"
        ) from err
    tmp.replace(dest)


def _ensure_binary() -> Path:
    binary = _binary_path()
    if binary.exists():
        return binary

    asset = _release_asset_name()
    print(f"cloudcosttree: downloading the CLI binary (v{__version__}, first run only)...", file=sys.stderr)
    _download(f"https://github.com/{RELEASES_REPO}/releases/download/v{__version__}/{asset}", binary)
    if platform.system() != "Windows":
        binary.chmod(binary.stat().st_mode | stat.S_IEXEC | stat.S_IXGRP | stat.S_IXOTH)

    _install_release_catalog(_home_dir() / "prices.json")
    return binary


def _install_release_catalog(prices: Path) -> None:
    """Downloads this release's prices.json next to the local one and
    keeps whichever is newer. The CLI refreshes ~/.cloudcosttree/prices.json
    on its own (and `cloudcosttree update-prices` does too), so the copy
    there is often newer than the one the release shipped with: writing the
    release's over it would roll prices back."""
    tmp = prices.with_name(prices.name + ".release")
    try:
        _download(f"https://github.com/{RELEASES_REPO}/releases/download/v{__version__}/prices.json", tmp)
    except RuntimeError as err:
        # Non-fatal: DefaultPricesPath() will fall back to whatever
        # `cloudcosttree update-prices` (network, no AWS account needed)
        # or a --prices flag supplies instead -- same soft-degrade the CLI
        # itself already applies to every other missing-data case.
        print(f"cloudcosttree: warning: {err}", file=sys.stderr)
        return
    if _catalog_is_newer(prices, tmp):
        tmp.unlink(missing_ok=True)
        return
    tmp.replace(prices)


# The catalog writer puts "metadata" first, so its freshness marker is in
# the first bytes of the (multi-megabyte) file: read only those, like the
# CLI's own catalogUpdatedAt (pkg/cost/catalog.go).
_METADATA_PREFIX_BYTES = 64 * 1024
_LAST_UPDATED = re.compile(r'"last_updated"\s*:\s*"([^"]+)"')
_UPDATED = re.compile(r'"updated"\s*:\s*"(\d{4}-\d{2}-\d{2})"')


def _catalog_updated_at(path: Path) -> Optional[datetime]:
    """The catalog's freshness marker (metadata.last_updated, RFC 3339;
    else the date-only metadata.updated, as the CLI's CatalogUpdatedTime
    reads it), or None when the file is missing or has neither."""
    try:
        with open(path, "rb") as f:
            head = f.read(_METADATA_PREFIX_BYTES).decode("utf-8", errors="replace")
    except OSError:
        return None
    m = _LAST_UPDATED.search(head)
    if m:
        try:
            # fromisoformat only takes "Z" from Python 3.11 on.
            t = datetime.fromisoformat(m.group(1).replace("Z", "+00:00"))
            return t if t.tzinfo else t.replace(tzinfo=timezone.utc)
        except ValueError:
            pass
    m = _UPDATED.search(head)
    if m:
        try:
            return datetime.strptime(m.group(1), "%Y-%m-%d").replace(tzinfo=timezone.utc)
        except ValueError:
            pass
    return None


def _catalog_is_newer(a: Path, b: Path) -> bool:
    """Whether catalog a should be kept over b: a has a readable freshness
    marker and b's is older or the same, or b has none. A missing or
    unreadable a never wins."""
    ta = _catalog_updated_at(a)
    if ta is None:
        return False
    tb = _catalog_updated_at(b)
    return tb is None or ta >= tb


def main() -> None:
    binary = _ensure_binary()
    result = subprocess.run([str(binary), *sys.argv[1:]])
    sys.exit(result.returncode)
