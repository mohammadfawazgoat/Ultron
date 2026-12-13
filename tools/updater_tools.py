"""Tools for inspecting installed version and checking/applying verified GitHub updates."""

from __future__ import annotations

from typing import Any

from core.updater import (
    check_for_update,
    download_and_verify_asset,
    launch_staged_update,
    resolve_packaged_install_dir,
)
from core.version import APP_VERSION, GITHUB_REPO


def get_installed_version() -> dict[str, str]:
    """Return Ultron's current installed version and official GitHub repository.

    Returns:
        Dictionary containing version, github_repo, and packaged_install_dir.
    """
    install_dir = resolve_packaged_install_dir()
    return {
        "version": APP_VERSION,
        "github_repo": GITHUB_REPO,
        "packaged_install_dir": str(install_dir) if install_dir else "(source checkout)",
    }


def check_for_app_updates() -> dict[str, Any]:
    """Check the official GitHub repository for a newer verified stable release of Ultron.

    Returns:
        Dictionary with update_available, current_version, latest_version, and status or error.
    """
    res = check_for_update()
    return {
        "update_available": res.update_available,
        "current_version": res.current_version,
        "latest_version": res.latest_version,
        "tag_name": res.tag_name,
        "release_url": res.release_url,
        "asset_name": res.asset.name if res.asset else "",
        "error": res.error,
    }


def install_app_update() -> dict[str, Any]:
    """Download, verify SHA-256 and Ed25519 signature, and install the latest GitHub update.

    Returns:
        Dictionary summarizing download/verification status or packaged restart outcome.
    """
    res = check_for_update()
    if res.error:
        return {"status": "unavailable", "error": res.error}
    if not res.update_available or res.asset is None:
        return {"status": "up_to_date", "version": res.current_version}

    path = download_and_verify_asset(res.asset, res.latest_version)
    install_dir = resolve_packaged_install_dir()
    if install_dir is None:
        return {
            "status": "downloaded_source_mode",
            "version": res.latest_version,
            "staged_path": str(path),
            "message": f"Verified v{res.latest_version} at {path}; running from source checkout.",
        }
    return launch_staged_update(
        asset_path=path,
        asset_kind=res.asset.kind,
        new_version=res.latest_version,
        install_dir=install_dir,
    )
