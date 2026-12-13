"""Automatic, cryptographically verified GitHub self-updater for Ultron."""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import platform
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from core.paths import get_data_dir, get_logs_dir, get_user_data_dir, load_settings
from core.version import (
    APP_NAME,
    APP_VERSION,
    DEFAULT_INSTALLER_ASSET,
    DEFAULT_PORTABLE_ASSET,
    GITHUB_API_LATEST_RELEASE,
    GITHUB_API_RELEASES,
    GITHUB_REPO,
    UPDATE_MANIFEST_FILENAME,
    UPDATE_PUBLIC_KEY_PEM,
    is_newer_version,
    parse_semver,
)

logger = logging.getLogger("ultron.updater")

_ALLOWED_GITHUB_HOSTS = {
    "api.github.com",
    "github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
    "releases.githubusercontent.com",
    "github-releases.githubusercontent.com",
}
_SAFE_NAME_RE = __import__("re").compile(r"^[A-Za-z0-9._-]+$")
_MAX_MANIFEST_BYTES = 512_000
_MAX_DOWNLOAD_BYTES = 1_500_000_000  # 1.5 GB ceiling
_MIN_CHECK_INTERVAL_SECONDS = 300.0
_FAILED_VERSION_COOLDOWN_SECONDS = 3600.0


class UpdateError(RuntimeError):
    """Raised when an update check, signature verification, or staged install fails."""


@dataclass
class ReleaseAssetInfo:
    """Resolved GitHub release asset metadata matched to the verified manifest."""

    name: str
    url: str
    sha256: str
    size: int
    kind: str  # 'portable_zip' or 'installer'


@dataclass
class UpdateCheckResult:
    """Outcome of querying GitHub Releases for a newer signed stable version."""

    update_available: bool
    current_version: str
    latest_version: str
    tag_name: str = ""
    release_url: str = ""
    manifest: dict[str, Any] | None = None
    asset: ReleaseAssetInfo | None = None
    error: str = ""
    rate_limited: bool = False


def get_updates_dir() -> Path:
    """Return the staging/backup directory for downloaded updates inside app-data."""
    path = get_user_data_dir() / "updates"
    path.mkdir(parents=True, exist_ok=True)
    return path


def get_update_state_path() -> Path:
    """Return path to persisted update state preventing restart loops and repeat downloads."""
    return get_data_dir() / "update_state.json"


def load_update_state() -> dict[str, Any]:
    """Read update state metadata from app-data safely."""
    path = get_update_state_path()
    default: dict[str, Any] = {
        "last_check_at": 0.0,
        "last_check_status": "",
        "failed_versions": {},
        "attempted_install": None,
        "staged_asset": None,
        "last_rollback": None,
        "last_success_version": "",
    }
    if not path.is_file():
        return default
    try:
        loaded = json.loads(path.read_text(encoding="utf-8-sig"))
        if isinstance(loaded, dict):
            default.update(loaded)
    except (OSError, json.JSONDecodeError):
        pass
    return default


def save_update_state(state: dict[str, Any]) -> None:
    """Atomically persist update state into app-data."""
    path = get_update_state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def record_startup_boot_result(updated_from: str = "") -> str | None:
    """Detect completed upgrades or failed restart attempts at startup to avoid loops."""
    state = load_update_state()
    notice: str | None = None
    now = time.time()

    rollback = state.get("last_rollback")
    if isinstance(rollback, dict) and rollback.get("version"):
        ver = str(rollback["version"])
        reason = str(rollback.get("reason", "New version failed startup health check"))
        failed = state.setdefault("failed_versions", {})
        prev = failed.get(ver) or {}
        failed[ver] = {
            "count": int(prev.get("count", 0)) + 2,
            "last_attempt_at": now,
            "reason": f"Rolled back automatically: {reason}",
        }
        state["last_rollback"] = None
        state["attempted_install"] = None
        save_update_state(state)
        return f"Update to {ver} failed startup check and was rolled back safely."

    attempted = state.get("attempted_install")
    if isinstance(attempted, dict) and attempted.get("target_version"):
        target_ver = str(attempted["target_version"])
        if parse_semver(APP_VERSION) == parse_semver(target_ver):
            state["last_success_version"] = APP_VERSION
            state["attempted_install"] = None
            state["staged_asset"] = None
            state.get("failed_versions", {}).pop(target_ver, None)
            save_update_state(state)
            from_ver = updated_from or str(attempted.get("from_version", ""))
            notice = f"Updated {APP_NAME} successfully to v{APP_VERSION}" + (
                f" (from v{from_ver})." if from_ver else "."
            )
        else:
            # Running older version shortly after attempted install -> record failure to prevent restart loop
            started_at = float(attempted.get("started_at", 0.0) or 0.0)
            if (now - started_at) < 900.0:
                failed = state.setdefault("failed_versions", {})
                prev = failed.get(target_ver) or {}
                failed[target_ver] = {
                    "count": int(prev.get("count", 0)) + 1,
                    "last_attempt_at": now,
                    "reason": "Application restarted on previous version before upgrade completed.",
                }
            state["attempted_install"] = None
            save_update_state(state)
    elif updated_from:
        notice = f"Updated {APP_NAME} to v{APP_VERSION} (from v{updated_from})."
        state["last_success_version"] = APP_VERSION
        save_update_state(state)

    return notice


def canonical_manifest_bytes(manifest: dict[str, Any]) -> bytes:
    """Serialize manifest without 'signature' for deterministic Ed25519 signing/verification."""
    payload = {k: v for k, v in manifest.items() if k != "signature"}
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")


def sign_manifest(manifest: dict[str, Any], private_key_pem: bytes) -> dict[str, Any]:
    """Sign an update manifest dictionary using an Ed25519 private key PEM."""
    key = serialization.load_pem_private_key(private_key_pem, password=None)
    if not isinstance(key, Ed25519PrivateKey):
        raise UpdateError("Release signing key must be an Ed25519 private key.")
    unsigned = {k: v for k, v in manifest.items() if k != "signature"}
    sig = key.sign(canonical_manifest_bytes(unsigned))
    signed = dict(unsigned)
    signed["signature"] = base64.b64encode(sig).decode("ascii")
    return signed


def verify_manifest_signature(
    manifest: dict[str, Any],
    public_key_pem: str = UPDATE_PUBLIC_KEY_PEM,
) -> tuple[bool, str]:
    """Verify an update manifest's Ed25519 signature against the embedded public key."""
    sig_b64 = manifest.get("signature")
    if not isinstance(sig_b64, str) or not sig_b64.strip():
        return False, "Update manifest is missing its cryptographic signature."
    try:
        pub = serialization.load_pem_public_key(public_key_pem.encode("ascii"))
        if not isinstance(pub, Ed25519PublicKey):
            return False, "Embedded public key is not Ed25519."
        sig_bytes = base64.b64decode(sig_b64.strip(), validate=True)
        pub.verify(sig_bytes, canonical_manifest_bytes(manifest))
        return True, ""
    except (ValueError, InvalidSignature, Exception) as exc:
        return False, f"Manifest cryptographic signature verification failed: {exc}"


def _validate_download_url(raw_url: str, *, allow_localhost_test: bool = False) -> str:
    parsed = urlparse((raw_url or "").strip())
    host = (parsed.hostname or "").lower()
    if allow_localhost_test and parsed.scheme in {"http", "https"} and host in {"127.0.0.1", "localhost", "::1"}:
        return raw_url.strip()
    if parsed.scheme != "https" or not host:
        raise UpdateError(f"Update URL rejected (HTTPS required): {raw_url}")
    if host not in _ALLOWED_GITHUB_HOSTS and not host.endswith(".githubusercontent.com"):
        raise UpdateError(f"Update URL host is not an official GitHub domain: {host}")
    return raw_url.strip()


class _StrictGitHubRedirectHandler(HTTPRedirectHandler):
    def __init__(self, *, allow_localhost_test: bool = False) -> None:
        super().__init__()
        self._allow_localhost_test = allow_localhost_test

    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Any:
        safe = _validate_download_url(newurl, allow_localhost_test=self._allow_localhost_test)
        return super().redirect_request(req, fp, code, msg, headers, safe)


def _urlopen_safe(url: str, timeout: float = 10.0, *, accept: str = "*/*", allow_localhost_test: bool = False) -> Any:
    safe_url = _validate_download_url(url, allow_localhost_test=allow_localhost_test)
    opener = build_opener(_StrictGitHubRedirectHandler(allow_localhost_test=allow_localhost_test))
    req = Request(
        safe_url,
        headers={
            "User-Agent": f"{APP_NAME}/{APP_VERSION} (+https://github.com/{GITHUB_REPO})",
            "Accept": accept,
        },
    )
    return opener.open(req, timeout=timeout)


def _fetch_json(url: str, timeout: float = 10.0, *, allow_localhost_test: bool = False) -> Any:
    with _urlopen_safe(
        url,
        timeout=timeout,
        accept="application/vnd.github+json, application/json",
        allow_localhost_test=allow_localhost_test,
    ) as resp:
        status = int(getattr(resp, "status", 200) or 200)
        if status != 200:
            raise UpdateError(f"Unexpected HTTP {status} from {url}")
        raw = resp.read(_MAX_MANIFEST_BYTES + 1)
        if len(raw) > _MAX_MANIFEST_BYTES:
            raise UpdateError("Remote JSON metadata exceeded maximum safe size.")
        return json.loads(raw.decode("utf-8"))


def sha256_file(path: Path) -> str:
    """Compute lowercase hexadecimal SHA-256 digest of a file."""
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _detect_arch() -> str:
    machine = platform.machine().lower()
    if machine in {"amd64", "x86_64", "x64"}:
        return "amd64"
    if machine in {"arm64", "aarch64"}:
        return "arm64"
    return machine or "amd64"


def _select_release_data(
    api_url: str,
    timeout: float,
    *,
    allow_localhost_test: bool = False,
) -> dict[str, Any]:
    """Fetch latest stable non-draft, non-prerelease release metadata."""
    data = _fetch_json(api_url, timeout=timeout, allow_localhost_test=allow_localhost_test)
    if isinstance(data, dict):
        if data.get("draft") or data.get("prerelease"):
            # Fall back to /releases list if /latest returned draft/prerelease unexpectedly
            releases_url = api_url[:-len("/latest")] if api_url.endswith("/latest") else GITHUB_API_RELEASES
            data = _fetch_json(releases_url, timeout=timeout, allow_localhost_test=allow_localhost_test)
        else:
            return data

    if isinstance(data, list):
        best: tuple[tuple[int, int, int], dict[str, Any]] | None = None
        for item in data:
            if not isinstance(item, dict) or item.get("draft") or item.get("prerelease"):
                continue
            sv = parse_semver(str(item.get("tag_name", "")))
            if sv is None:
                continue
            if best is None or sv > best[0]:
                best = (sv, item)
        if best is not None:
            return best[1]
    raise UpdateError("No stable non-draft, non-prerelease GitHub release was found.")


def check_for_update(
    *,
    current_version: str = APP_VERSION,
    api_url: str = GITHUB_API_LATEST_RELEASE,
    timeout_seconds: float = 10.0,
    public_key_pem: str = UPDATE_PUBLIC_KEY_PEM,
    prefer_installer: bool | None = None,
    allow_localhost_test: bool = False,
) -> UpdateCheckResult:
    """Query GitHub Releases, verify signed manifest metadata, and determine if an update applies."""
    if sys.platform != "win32":
        return UpdateCheckResult(
            update_available=False,
            current_version=current_version,
            latest_version=current_version,
            error="Automatic binary updates currently target Windows builds.",
        )

    timeout = max(2.0, min(30.0, float(timeout_seconds)))
    try:
        release = _select_release_data(api_url, timeout=timeout, allow_localhost_test=allow_localhost_test)
    except HTTPError as exc:
        rate_limited = exc.code in {403, 429}
        msg = (
            f"GitHub API rate limit encountered (HTTP {exc.code})."
            if rate_limited
            else (
                "No published stable GitHub release found (HTTP 404)."
                if exc.code == 404
                else f"GitHub release check failed with HTTP {exc.code}."
            )
        )
        return UpdateCheckResult(
            update_available=False,
            current_version=current_version,
            latest_version=current_version,
            error=msg,
            rate_limited=rate_limited,
        )
    except (URLError, TimeoutError, OSError, UpdateError, json.JSONDecodeError) as exc:
        return UpdateCheckResult(
            update_available=False,
            current_version=current_version,
            latest_version=current_version,
            error=f"Update check unavailable: {exc}",
        )

    tag_name = str(release.get("tag_name", "")).strip()
    release_url = str(release.get("html_url", "")).strip()
    parsed_latest = parse_semver(tag_name)
    if parsed_latest is None:
        return UpdateCheckResult(
            update_available=False,
            current_version=current_version,
            latest_version=current_version,
            tag_name=tag_name,
            release_url=release_url,
            error=f"Release tag '{tag_name}' is not a valid stable semantic version.",
        )

    latest_version = ".".join(str(x) for x in parsed_latest)
    if not is_newer_version(latest_version, current_version):
        return UpdateCheckResult(
            update_available=False,
            current_version=current_version,
            latest_version=latest_version,
            tag_name=tag_name,
            release_url=release_url,
        )

    release_assets = {
        str(a.get("name", "")): a
        for a in (release.get("assets") or [])
        if isinstance(a, dict) and a.get("name") and a.get("browser_download_url")
    }
    manifest_asset = release_assets.get(UPDATE_MANIFEST_FILENAME)
    if manifest_asset is None:
        return UpdateCheckResult(
            update_available=False,
            current_version=current_version,
            latest_version=latest_version,
            tag_name=tag_name,
            release_url=release_url,
            error=f"Release {tag_name} is missing trusted '{UPDATE_MANIFEST_FILENAME}'.",
        )

    try:
        manifest = _fetch_json(
            str(manifest_asset["browser_download_url"]),
            timeout=timeout,
            allow_localhost_test=allow_localhost_test,
        )
    except Exception as exc:
        return UpdateCheckResult(
            update_available=False,
            current_version=current_version,
            latest_version=latest_version,
            tag_name=tag_name,
            release_url=release_url,
            error=f"Could not download update manifest: {exc}",
        )

    if not isinstance(manifest, dict):
        return UpdateCheckResult(
            update_available=False,
            current_version=current_version,
            latest_version=latest_version,
            tag_name=tag_name,
            release_url=release_url,
            error="Invalid update manifest structure.",
        )

    sig_ok, sig_err = verify_manifest_signature(manifest, public_key_pem=public_key_pem)
    if not sig_ok:
        return UpdateCheckResult(
            update_available=False,
            current_version=current_version,
            latest_version=latest_version,
            tag_name=tag_name,
            release_url=release_url,
            error=sig_err,
        )

    manifest_ver = parse_semver(str(manifest.get("version", "")))
    if manifest_ver != parsed_latest:
        return UpdateCheckResult(
            update_available=False,
            current_version=current_version,
            latest_version=latest_version,
            tag_name=tag_name,
            release_url=release_url,
            error=f"Manifest version '{manifest.get('version')}' does not match release tag '{tag_name}'.",
        )

    manifest_assets = manifest.get("assets") or ([] if manifest.get("asset") is None else [manifest["asset"]])
    arch = _detect_arch()
    use_installer = bool(prefer_installer) if prefer_installer is not None else False
    preferred_kinds = ("installer", "portable_zip") if use_installer else ("portable_zip", "installer")

    selected: ReleaseAssetInfo | None = None
    for kind in preferred_kinds:
        for entry in manifest_assets:
            if not isinstance(entry, dict):
                continue
            name = str(entry.get("name", "")).strip()
            entry_kind = str(entry.get("kind", "")).strip() or (
                "portable_zip" if name.lower().endswith(".zip") else "installer"
            )
            entry_arch = str(entry.get("arch", "amd64")).lower()
            sha = str(entry.get("sha256", "")).strip().lower()
            size = int(entry.get("size", 0) or 0)
            if entry_kind != kind or (entry_arch and entry_arch != arch):
                continue
            if not _SAFE_NAME_RE.fullmatch(name) or len(sha) != 64:
                continue
            gh_asset = release_assets.get(name)
            if gh_asset is None:
                continue
            selected = ReleaseAssetInfo(
                name=name,
                url=str(gh_asset["browser_download_url"]),
                sha256=sha,
                size=size,
                kind=entry_kind,
            )
            break
        if selected is not None:
            break

    if selected is None:
        return UpdateCheckResult(
            update_available=False,
            current_version=current_version,
            latest_version=latest_version,
            tag_name=tag_name,
            release_url=release_url,
            error=f"No compatible verified release asset found for {sys.platform}/{arch}.",
        )

    return UpdateCheckResult(
        update_available=True,
        current_version=current_version,
        latest_version=latest_version,
        tag_name=tag_name,
        release_url=release_url,
        manifest=manifest,
        asset=selected,
    )


def download_and_verify_asset(
    asset: ReleaseAssetInfo,
    version: str,
    *,
    timeout_seconds: float = 120.0,
    allow_localhost_test: bool = False,
    on_progress: Callable[[int, int], None] | None = None,
) -> Path:
    """Download an update asset into staging and verify byte size + SHA-256 strictly."""
    if not _SAFE_NAME_RE.fullmatch(asset.name):
        raise UpdateError(f"Unsafe update filename rejected: {asset.name}")
    ver_tuple = parse_semver(version)
    if ver_tuple is None:
        raise UpdateError(f"Invalid update version: {version}")
    ver_clean = ".".join(str(x) for x in ver_tuple)

    staging_dir = (get_updates_dir() / "staging" / ver_clean).resolve()
    staging_dir.mkdir(parents=True, exist_ok=True)
    dest = (staging_dir / asset.name).resolve()
    if staging_dir not in dest.parents:
        raise UpdateError("Staged download path escaped staging directory.")

    # Reuse already verified asset instead of re-downloading
    if dest.is_file() and sha256_file(dest).lower() == asset.sha256.lower():
        if asset.size <= 0 or dest.stat().st_size == asset.size:
            return dest

    part_file = dest.with_suffix(dest.suffix + ".part")
    digest = hashlib.sha256()
    downloaded = 0
    try:
        with _urlopen_safe(asset.url, timeout=timeout_seconds, allow_localhost_test=allow_localhost_test) as resp:
            status = int(getattr(resp, "status", 200) or 200)
            if status != 200:
                raise UpdateError(f"Asset download failed with HTTP {status}")
            with part_file.open("wb") as out:
                while True:
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    downloaded += len(chunk)
                    if downloaded > _MAX_DOWNLOAD_BYTES:
                        raise UpdateError("Downloaded update exceeds maximum size limit.")
                    out.write(chunk)
                    digest.update(chunk)
                    if on_progress is not None:
                        on_progress(downloaded, asset.size)
    except Exception as exc:
        part_file.unlink(missing_ok=True)
        if isinstance(exc, UpdateError):
            raise
        raise UpdateError(f"Asset download failed: {exc}") from exc

    if asset.size > 0 and downloaded != asset.size:
        part_file.unlink(missing_ok=True)
        raise UpdateError(f"Downloaded size mismatch ({downloaded} bytes != expected {asset.size} bytes).")

    actual_sha = digest.hexdigest().lower()
    if actual_sha != asset.sha256.lower():
        part_file.unlink(missing_ok=True)
        raise UpdateError(f"SHA-256 verification failed ({actual_sha} != {asset.sha256}).")

    os.replace(part_file, dest)
    return dest


def safe_extract_zip(zip_path: Path, extract_dir: Path) -> Path:
    """Extract a verified release ZIP archive with path-traversal and symlink protection."""
    target_root = extract_dir.resolve()
    if target_root.exists():
        shutil.rmtree(target_root, ignore_errors=True)
    target_root.mkdir(parents=True, exist_ok=True)

    with zipfile.ZipFile(zip_path, "r") as zf:
        infos = zf.infolist()
        if not infos:
            raise UpdateError("Update ZIP archive is empty.")
        for info in infos:
            raw_name = info.filename.replace("\\", "/")
            if not raw_name or raw_name.startswith("/") or ":" in raw_name:
                raise UpdateError(f"Unsafe archive entry path rejected: {info.filename}")
            parts = Path(raw_name).parts
            if ".." in parts:
                raise UpdateError(f"Path traversal entry rejected: {info.filename}")
            mode = (info.external_attr >> 16) & 0o170000
            if mode == stat.S_IFLNK:
                raise UpdateError(f"Symbolic link inside update archive rejected: {info.filename}")
            dest = (target_root / raw_name).resolve()
            if dest != target_root and target_root not in dest.parents:
                raise UpdateError(f"Extracted path escapes staging directory: {info.filename}")
        zf.extractall(target_root)

    # Support either top-level Ultron.exe or single wrapper folder Ultron/Ultron.exe
    if (target_root / f"{APP_NAME}.exe").is_file():
        return target_root
    nested = target_root / APP_NAME
    if (nested / f"{APP_NAME}.exe").is_file():
        return nested
    for child in target_root.iterdir():
        if child.is_dir() and (child / f"{APP_NAME}.exe").is_file():
            return child
    raise UpdateError(f"Extracted update package does not contain {APP_NAME}.exe.")


def verify_staged_application(staged_app_dir: Path, *, run_smoke_check: bool = True) -> None:
    """Validate extracted files cleanly before touching the live installation."""
    exe = staged_app_dir / f"{APP_NAME}.exe"
    if not exe.is_file():
        raise UpdateError(f"Missing {APP_NAME}.exe in staged update directory.")
    if not run_smoke_check:
        return
    proc = subprocess.run(
        [str(exe), "--self-check"],
        cwd=str(staged_app_dir),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=45,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()[-400:]
        raise UpdateError(f"Staged binary smoke check failed (exit {proc.returncode}): {detail}")


def resolve_packaged_install_dir() -> Path | None:
    """Return the writable packaged application folder when running as frozen Ultron.exe."""
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        if (exe_dir / f"{APP_NAME}.exe").is_file():
            return exe_dir
    return None


def _ps_literal(value: str) -> str:
    """Render a string as a safe PowerShell single-quoted literal."""
    return "'" + str(value).replace("'", "''") + "'"


def _write_detached_update_helper(
    *,
    staged_dir: Path,
    install_dir: Path,
    backup_dir: Path,
    state_path: Path,
    log_path: Path,
    parent_pid: int,
    old_version: str,
    new_version: str,
    relaunch_args: list[str],
    staging_cleanup_dir: Path,
) -> Path:
    """Generate the standalone detached PowerShell swap + health-check + rollback script."""
    script_path = get_updates_dir() / f"apply_update_{new_version}.ps1"
    relaunch_json = json.dumps(relaunch_args)
    script = f"""param()
$ErrorActionPreference = "Stop"
$StagedDir = {_ps_literal(str(staged_dir))}
$InstallDir = {_ps_literal(str(install_dir))}
$BackupDir = {_ps_literal(str(backup_dir))}
$StatePath = {_ps_literal(str(state_path))}
$LogPath = {_ps_literal(str(log_path))}
$CleanupDir = {_ps_literal(str(staging_cleanup_dir))}
$ParentPid = {int(parent_pid)}
$OldVersion = {_ps_literal(old_version)}
$NewVersion = {_ps_literal(new_version)}
$ExeName = "{APP_NAME}.exe"
$ExtraArgs = @()
if ({_ps_literal(relaunch_json)} -ne '[]') {{
    $parsedExtra = ConvertFrom-Json {_ps_literal(relaunch_json)}
    if ($null -ne $parsedExtra) {{
        $ExtraArgs = @($parsedExtra | Where-Object {{ -not [string]::IsNullOrWhiteSpace($_) }})
    }}
}}

function Write-ULog([string]$Msg) {{
    $dir = Split-Path -Parent $LogPath
    if (-not (Test-Path -LiteralPath $dir)) {{ New-Item -ItemType Directory -Force -Path $dir | Out-Null }}
    "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') $Msg" | Out-File -FilePath $LogPath -Append -Encoding utf8
}}

function Set-RollbackState([string]$Reason) {{
    try {{
        $st = $null
        if (Test-Path -LiteralPath $StatePath) {{
            $st = Get-Content -LiteralPath $StatePath -Raw | ConvertFrom-Json
        }}
        if (-not $st) {{
            $st = New-Object PSObject
        }}
        $rb = [PSCustomObject]@{{ version = $NewVersion; from_version = $OldVersion; reason = $Reason; at = (Get-Date -Format o) }}
        $st | Add-Member -MemberType NoteProperty -Name "last_rollback" -Value $rb -Force
        $jsonOut = $st | ConvertTo-Json -Depth 6
        [System.IO.File]::WriteAllText($StatePath, $jsonOut, (New-Object System.Text.UTF8Encoding($false)))
    }} catch {{}}
}}

Write-ULog "=== Helper update start: v$OldVersion -> v$NewVersion (ParentPid=$ParentPid) ==="
if ($ParentPid -gt 0) {{
    for ($i = 0; $i -lt 120; $i++) {{
        $p = Get-Process -Id $ParentPid -ErrorAction SilentlyContinue
        if (-not $p) {{ break }}
        Start-Sleep -Milliseconds 250
    }}
    $p = Get-Process -Id $ParentPid -ErrorAction SilentlyContinue
    if ($p) {{
        Write-ULog "Parent PID $ParentPid still running after wait; stopping gracefully."
        Stop-Process -Id $ParentPid -Force -ErrorAction SilentlyContinue
        Start-Sleep -Milliseconds 600
    }}
}}

if (Test-Path -LiteralPath $BackupDir) {{
    Remove-Item -LiteralPath $BackupDir -Recurse -Force -ErrorAction SilentlyContinue
}}
New-Item -ItemType Directory -Force -Path $BackupDir | Out-Null
New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null

$swapped = $false
try {{
    # Backup existing application files while preserving install directory root
    Get-ChildItem -LiteralPath $InstallDir -Force | ForEach-Object {{
        Move-Item -LiteralPath $_.FullName -Destination (Join-Path $BackupDir $_.Name) -Force
    }}
    Write-ULog "Backed up existing installation to $BackupDir"

    Get-ChildItem -LiteralPath $StagedDir -Force | ForEach-Object {{
        Copy-Item -LiteralPath $_.FullName -Destination (Join-Path $InstallDir $_.Name) -Recurse -Force
    }}
    $swapped = $true
    Write-ULog "Copied staged v$NewVersion binaries into $InstallDir"

    $TargetExe = Join-Path $InstallDir $ExeName
    if (-not (Test-Path -LiteralPath $TargetExe)) {{
        throw "Updated executable missing at $TargetExe"
    }}

    $LaunchArgs = @("--updated-from=$OldVersion") + $ExtraArgs
    $child = Start-Process -FilePath $TargetExe -ArgumentList $LaunchArgs -WorkingDirectory $InstallDir -PassThru
    Start-Sleep -Seconds 3
    if ($child.HasExited -and $child.ExitCode -ne 0) {{
        throw "New version exited prematurely with exit code $($child.ExitCode)"
    }}
    Write-ULog "Launched updated v$NewVersion (PID=$($child.Id)). Cleanup staging."
    Remove-Item -LiteralPath $CleanupDir -Recurse -Force -ErrorAction SilentlyContinue
}} catch {{
    $errMsg = $_.Exception.Message
    Write-ULog "UPDATE FAILED: $errMsg"
    if ($swapped) {{
        try {{
            Get-ChildItem -LiteralPath $InstallDir -Force | Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
            Get-ChildItem -LiteralPath $BackupDir -Force | ForEach-Object {{
                Move-Item -LiteralPath $_.FullName -Destination (Join-Path $InstallDir $_.Name) -Force
            }}
            Write-ULog "Rollback restored v$OldVersion into $InstallDir"
        }} catch {{
            Write-ULog "Rollback error: $($_.Exception.Message)"
        }}
    }}
    Set-RollbackState $errMsg
    $FallbackExe = Join-Path $InstallDir $ExeName
    if (Test-Path -LiteralPath $FallbackExe) {{
        Start-Process -FilePath $FallbackExe -WorkingDirectory $InstallDir | Out-Null
        Write-ULog "Relaunched rolled-back v$OldVersion"
    }}
}}
"""
    script_path.write_text(script, encoding="utf-8")
    return script_path


def launch_staged_update(
    *,
    asset_path: Path,
    asset_kind: str,
    new_version: str,
    install_dir: Path,
    current_version: str = APP_VERSION,
    parent_pid: int | None = None,
    run_smoke_check: bool = True,
    relaunch_args: list[str] | None = None,
    quit_callback: Callable[[], None] | None = None,
) -> dict[str, Any]:
    """Stage/verify extracted binaries and launch detached installer/swap helper with rollback."""
    pid = os.getpid() if parent_pid is None else int(parent_pid)
    resolved_install = install_dir.resolve()
    data_root = get_user_data_dir().resolve()
    if resolved_install == data_root or data_root in resolved_install.parents:
        raise UpdateError("Refusing to swap inside user app-data directory.")

    state = load_update_state()
    state["attempted_install"] = {
        "target_version": new_version,
        "from_version": current_version,
        "started_at": time.time(),
    }
    save_update_state(state)

    if asset_kind == "portable_zip":
        extract_root = get_updates_dir() / "extracted" / new_version
        staged_app_dir = safe_extract_zip(asset_path, extract_root)
        verify_staged_application(staged_app_dir, run_smoke_check=run_smoke_check)

        backup_dir = get_updates_dir() / f"backup_{current_version}_{int(time.time())}"
        helper = _write_detached_update_helper(
            staged_dir=staged_app_dir,
            install_dir=resolved_install,
            backup_dir=backup_dir,
            state_path=get_update_state_path(),
            log_path=get_logs_dir() / "updater.log",
            parent_pid=pid,
            old_version=current_version,
            new_version=new_version,
            relaunch_args=relaunch_args or [],
            staging_cleanup_dir=asset_path.parent,
        )
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        subprocess.Popen(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(helper)],
            cwd=str(get_updates_dir()),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=flags,
            close_fds=True,
        )
    else:
        # Fallback to signed Inno Setup silent upgrade when directory is not writable or zip missing
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        cmd = [
            str(asset_path),
            "/SP-",
            "/VERYSILENT",
            "/SUPPRESSMSGBOXES",
            "/NORESTART",
            "/CLOSEAPPLICATIONS",
            f"/DIR={resolved_install}",
        ]
        subprocess.Popen(
            cmd,
            cwd=str(asset_path.parent),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=flags,
            close_fds=True,
        )

    if quit_callback is not None:
        quit_callback()
    return {"status": "installing", "target_version": new_version, "install_dir": str(resolved_install)}


def should_skip_auto_update(
    state: dict[str, Any],
    *,
    candidate_version: str = "",
    force: bool = False,
) -> tuple[bool, str]:
    """Prevent excessive network polling and infinite restart/retry loops."""
    if force:
        return False, ""
    now = time.time()
    if candidate_version:
        failed = (state.get("failed_versions") or {}).get(candidate_version)
        if isinstance(failed, dict):
            count = int(failed.get("count", 0) or 0)
            last_attempt = float(failed.get("last_attempt_at", 0.0) or 0.0)
            if count >= 2 and (now - last_attempt) < _FAILED_VERSION_COOLDOWN_SECONDS:
                return True, f"Skipping {candidate_version} temporarily after recent failure."
    else:
        last_check = float(state.get("last_check_at", 0.0) or 0.0)
        if last_check and (now - last_check) < _MIN_CHECK_INTERVAL_SECONDS:
            return True, "Recent update check still fresh."
    return False, ""


def run_startup_update_flow(
    *,
    on_status: Callable[[str], None] | None = None,
    on_log: Callable[[str], None] | None = None,
    is_busy: Callable[[], bool] | None = None,
    quit_callback: Callable[[], None] | None = None,
    install_dir: Path | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Background startup check -> download -> verify -> idle-safe install & restart."""
    def _status(msg: str) -> None:
        if on_status is not None:
            on_status(msg)

    def _log(msg: str) -> None:
        logger.info("%s", msg)
        if on_log is not None:
            on_log(msg)

    settings = load_settings()
    if not force and not bool(settings.get("auto_update", True)):
        return {"status": "disabled"}

    state = load_update_state()
    skip_poll, skip_reason = should_skip_auto_update(state, force=force)
    if skip_poll and not getattr(sys, "frozen", False):
        return {"status": "skipped", "reason": skip_reason}

    timeout = float(settings.get("update_check_timeout", 8.0) or 8.0)
    target_install_dir = install_dir or resolve_packaged_install_dir()
    writable = bool(target_install_dir and os.access(target_install_dir, os.W_OK))

    res = check_for_update(
        timeout_seconds=timeout,
        prefer_installer=(not writable and target_install_dir is not None),
    )
    state = load_update_state()
    state["last_check_at"] = time.time()
    state["last_check_status"] = res.error or (f"update_available:{res.latest_version}" if res.update_available else "up_to_date")
    save_update_state(state)

    if res.error:
        _log(f"Update check skipped cleanly: {res.error}")
        return {"status": "unavailable", "error": res.error}

    if not res.update_available or res.asset is None:
        return {"status": "up_to_date", "version": res.current_version}

    skip_ver, skip_ver_reason = should_skip_auto_update(state, candidate_version=res.latest_version, force=force)
    if skip_ver:
        _log(skip_ver_reason)
        return {"status": "cooldown", "version": res.latest_version, "reason": skip_ver_reason}

    _status(f"Downloading Ultron v{res.latest_version} update...")
    _log(f"Update available: v{res.latest_version} ({res.asset.name})")

    try:
        asset_path = download_and_verify_asset(res.asset, res.latest_version, timeout_seconds=120.0)
    except UpdateError as exc:
        _log(f"Update download/verification failed: {exc}")
        _status(f"Failed: Update verification failed ({res.latest_version})")
        failed = state.setdefault("failed_versions", {})
        prev = failed.get(res.latest_version) or {}
        failed[res.latest_version] = {
            "count": int(prev.get("count", 0)) + 1,
            "last_attempt_at": time.time(),
            "reason": str(exc),
        }
        save_update_state(state)
        return {"status": "failed", "error": str(exc)}

    state["staged_asset"] = {"version": res.latest_version, "path": str(asset_path), "sha256": res.asset.sha256}
    save_update_state(state)

    if target_install_dir is None:
        # Running directly from source checkout — never overwrite developer git files automatically
        _status(f"Completed: v{res.latest_version} verified (source mode).")
        _log(f"Downloaded & verified v{res.latest_version} at {asset_path}. Running from source checkout; skipped binary swap.")
        return {
            "status": "staged_source_mode",
            "version": res.latest_version,
            "asset_path": str(asset_path),
        }

    # Wait politely while a user command, speech output, or SafetyGate modal is active
    wait_deadline = time.monotonic() + 300.0
    while is_busy is not None and is_busy() and time.monotonic() < wait_deadline:
        _status(f"Update v{res.latest_version} ready; waiting for current task...")
        time.sleep(1.0)
    if is_busy is not None and is_busy():
        _log(f"Deferred installing v{res.latest_version} because Ultron is still busy.")
        return {"status": "deferred_busy", "version": res.latest_version, "asset_path": str(asset_path)}

    _status(f"Installing Ultron v{res.latest_version} and restarting...")
    _log(f"Applying verified update v{res.latest_version} -> {target_install_dir}")
    try:
        return launch_staged_update(
            asset_path=asset_path,
            asset_kind=res.asset.kind,
            new_version=res.latest_version,
            install_dir=target_install_dir,
            quit_callback=quit_callback,
        )
    except UpdateError as exc:
        _log(f"Staged verification failed before swap: {exc}")
        _status(f"Failed: Staged v{res.latest_version} failed self-check.")
        failed = state.setdefault("failed_versions", {})
        prev = failed.get(res.latest_version) or {}
        failed[res.latest_version] = {
            "count": int(prev.get("count", 0)) + 2,
            "last_attempt_at": time.time(),
            "reason": str(exc),
        }
        save_update_state(state)
        return {"status": "failed", "error": str(exc)}


def start_background_update_check(
    *,
    on_status: Callable[[str], None] | None = None,
    on_log: Callable[[str], None] | None = None,
    is_busy: Callable[[], bool] | None = None,
    quit_callback: Callable[[], None] | None = None,
    delay_seconds: float = 2.5,
) -> threading.Thread:
    """Launch non-blocking startup update thread after HUD initialization."""
    def _runner() -> None:
        if delay_seconds > 0:
            time.sleep(delay_seconds)
        try:
            run_startup_update_flow(
                on_status=on_status,
                on_log=on_log,
                is_busy=is_busy,
                quit_callback=quit_callback,
            )
        except Exception:
            logger.exception("Unhandled exception inside background updater")

    thread = threading.Thread(target=_runner, name="UltronAutoUpdater", daemon=True)
    thread.start()
    return thread


def generate_signed_release_manifest(
    version: str,
    asset_paths: list[Path],
    private_key_path: Path,
    output_manifest_path: Path,
) -> dict[str, Any]:
    """Create and Ed25519-sign ultron-update-manifest.json for release assets."""
    parsed = parse_semver(version)
    if parsed is None:
        raise UpdateError(f"Invalid release version: {version}")
    ver_clean = ".".join(str(x) for x in parsed)
    priv_bytes = private_key_path.read_bytes()

    entries: list[dict[str, Any]] = []
    for p in asset_paths:
        if not p.is_file():
            raise UpdateError(f"Release asset missing: {p}")
        entries.append(
            {
                "name": p.name,
                "kind": "portable_zip" if p.name.lower().endswith(".zip") else "installer",
                "arch": "amd64",
                "sha256": sha256_file(p),
                "size": p.stat().st_size,
            }
        )

    manifest: dict[str, Any] = {
        "schema_version": 1,
        "app": APP_NAME,
        "repo": GITHUB_REPO,
        "version": ver_clean,
        "tag": f"v{ver_clean}",
        "published_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "platform": "win32",
        "arch": "amd64",
        "assets": entries,
        "min_updater_version": "1.3.0",
    }
    signed = sign_manifest(manifest, priv_bytes)
    output_manifest_path.write_text(json.dumps(signed, indent=2) + "\n", encoding="utf-8")
    return signed
