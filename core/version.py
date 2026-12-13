"""Canonical version, GitHub release target, and embedded update verification key."""

from __future__ import annotations

import re

APP_NAME = "Ultron"
APP_VERSION = "1.3.0"
GITHUB_REPO = "mohammadfawazgoat/Ultron"
GITHUB_RELEASE_PAGE = f"https://github.com/{GITHUB_REPO}/releases"
GITHUB_API_LATEST_RELEASE = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
GITHUB_API_RELEASES = f"https://api.github.com/repos/{GITHUB_REPO}/releases"
UPDATE_MANIFEST_FILENAME = "ultron-update-manifest.json"
DEFAULT_PORTABLE_ASSET = "Ultron-win64.zip"
DEFAULT_INSTALLER_ASSET = "Ultron-Setup.exe"

# Embedded Ed25519 public key used to authenticate GitHub release manifests.
# The matching private key is kept strictly outside this repository.
UPDATE_PUBLIC_KEY_PEM = """-----BEGIN PUBLIC KEY-----
MCowBQYDK2VwAyEAmlhf5+EXROvi5hkgnOSvlRKFOLcr/MyROfESXiCgRyY=
-----END PUBLIC KEY-----"""

_SEMVER_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)$")


def parse_semver(version: str) -> tuple[int, int, int] | None:
    """Parse a strict numeric semantic version string ('v1.3.0' or '1.3.0')."""
    match = _SEMVER_RE.fullmatch((version or "").strip())
    if not match:
        return None
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def is_newer_version(candidate: str, current: str = APP_VERSION) -> bool:
    """Return True if candidate is a strictly newer stable semantic version than current."""
    cand = parse_semver(candidate)
    curr = parse_semver(current)
    if cand is None or curr is None:
        return False
    return cand > curr
