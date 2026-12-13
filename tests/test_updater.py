"""Comprehensive automated and integration tests for Ultron's verified GitHub updater."""

from __future__ import annotations

import hashlib
import http.server
import json
import os
import shutil
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from core.capabilities import CapabilityRegistry
from core.memory import MemoryStore
from core.paths import get_api_key, get_settings_path, load_settings, save_api_key, save_settings
from core.updater import (
    ReleaseAssetInfo,
    UpdateError,
    check_for_update,
    download_and_verify_asset,
    generate_signed_release_manifest,
    launch_staged_update,
    load_update_state,
    record_startup_boot_result,
    run_startup_update_flow,
    safe_extract_zip,
    save_update_state,
    sha256_file,
    should_skip_auto_update,
    sign_manifest,
    verify_manifest_signature,
)
from core.version import APP_VERSION, is_newer_version, parse_semver


def _make_ephemeral_keys() -> tuple[bytes, str]:
    priv = Ed25519PrivateKey.generate()
    priv_pem = priv.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    pub_pem = priv.public_key().public_bytes(
        serialization.Encoding.PEM,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode("ascii")
    return priv_pem, pub_pem


class _FixtureHTTPServer:
    """Thread-backed local HTTP server serving mock GitHub API & release assets."""

    def __init__(self, routes: dict[str, tuple[int, bytes, str]]) -> None:
        self.routes = routes
        outer = self

        class _Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                item = outer.routes.get(self.path)
                if item is None:
                    self.send_response(404)
                    self.end_headers()
                    return
                code, body, ctype = item
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args: object) -> None:
                return

        self.server = socketserver.TCPServer(("127.0.0.1", 0), _Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self) -> "_FixtureHTTPServer":
        self.thread.start()
        return self

    def __exit__(self, *args: object) -> None:
        self.server.shutdown()
        self.server.server_close()


class UpdaterUnitAndIntegrationTests(unittest.TestCase):
    def test_semver_parsing_and_comparison(self) -> None:
        self.assertEqual(parse_semver("v1.3.0"), (1, 3, 0))
        self.assertIsNone(parse_semver("v1.3.0-rc1"))
        self.assertTrue(is_newer_version("1.3.0", "1.2.10"))
        self.assertTrue(is_newer_version("v1.10.0", "1.3.0"))
        self.assertFalse(is_newer_version("1.3.0", "1.3.0"))
        self.assertFalse(is_newer_version("1.2.9", "1.3.0"))

    def test_signature_and_tamper_rejection(self) -> None:
        priv_pem, pub_pem = _make_ephemeral_keys()
        signed = sign_manifest({"version": "1.3.0", "assets": []}, priv_pem)
        ok, err = verify_manifest_signature(signed, public_key_pem=pub_pem)
        self.assertTrue(ok, err)

        tampered = dict(signed)
        tampered["version"] = "9.9.9"
        ok2, err2 = verify_manifest_signature(tampered, public_key_pem=pub_pem)
        self.assertFalse(ok2)
        self.assertIn("failed", err2.lower())

        https_err = False
        try:
            download_and_verify_asset(
                ReleaseAssetInfo(name="Ultron-win64.zip", url="http://evil.example.com/u.zip", sha256="0" * 64, size=10, kind="portable_zip"),
                "1.3.0",
            )
        except UpdateError as exc:
            https_err = "HTTPS required" in str(exc)
        self.assertTrue(https_err)

    def test_zip_extraction_rejects_path_traversal_and_up_to_date_skips_download(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            tpath = Path(tmp)
            bad_zip = tpath / "bad.zip"
            with zipfile.ZipFile(bad_zip, "w") as zf:
                zf.writestr("../../evil.txt", "pwned")
            with self.assertRaises(UpdateError):
                safe_extract_zip(bad_zip, tpath / "out")

            # Up-to-date check returns update_available=False with no errors
            routes = {
                "/releases/latest": (
                    200,
                    json.dumps({"tag_name": f"v{APP_VERSION}", "draft": False, "prerelease": False, "assets": []}).encode(),
                    "application/json",
                )
            }
            with _FixtureHTTPServer(routes) as srv:
                res = check_for_update(
                    current_version=APP_VERSION,
                    api_url=f"http://127.0.0.1:{srv.port}/releases/latest",
                    allow_localhost_test=True,
                )
            self.assertFalse(res.update_available)
            self.assertEqual(res.error, "")

    def test_network_unavailable_and_corrupted_download_fail_safely(self) -> None:
        # Network unavailable -> graceful non-crashing error
        res = check_for_update(api_url="http://127.0.0.1:1/releases/latest", timeout_seconds=2.0, allow_localhost_test=True)
        self.assertFalse(res.update_available)
        self.assertTrue(res.error)

        # Corrupted asset -> SHA-256 rejection and .part cleanup
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"ULTRON_DATA_DIR": tmp}):
            good_bytes = b"not-the-expected-payload"
            expected_sha = hashlib.sha256(b"real-payload").hexdigest()
            routes = {"/asset.zip": (200, good_bytes, "application/zip")}
            with _FixtureHTTPServer(routes) as srv:
                with self.assertRaises(UpdateError) as ctx:
                    download_and_verify_asset(
                        ReleaseAssetInfo(
                            name="Ultron-win64.zip",
                            url=f"http://127.0.0.1:{srv.port}/asset.zip",
                            sha256=expected_sha,
                            size=len(good_bytes),
                            kind="portable_zip",
                        ),
                        "1.4.0",
                        allow_localhost_test=True,
                    )
            self.assertIn("SHA-256 verification failed", str(ctx.exception))
            self.assertFalse((Path(tmp) / "updates" / "staging" / "1.4.0" / "Ultron-win64.zip").exists())

    def test_restart_loop_prevention_and_draft_prerelease_ignoring(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"ULTRON_DATA_DIR": tmp}):
            # Simulate previous restart back onto older version after attempted 1.4.0 install
            save_update_state(
                {
                    "last_check_at": 0.0,
                    "failed_versions": {"1.4.0": {"count": 1, "last_attempt_at": time.time(), "reason": "prior"}},
                    "attempted_install": {"target_version": "1.4.0", "from_version": "1.3.0", "started_at": time.time()},
                }
            )
            with mock.patch("core.updater.APP_VERSION", "1.3.0"):
                record_startup_boot_result()
            state = load_update_state()
            skip, _ = should_skip_auto_update(state, candidate_version="1.4.0")
            self.assertTrue(skip)

        # Draft/prerelease ignored, picks highest stable release in /releases fallback
        priv_pem, pub_pem = _make_ephemeral_keys()
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            zpath = Path(tmp) / "Ultron-win64.zip"
            with zipfile.ZipFile(zpath, "w") as zf:
                zf.writestr("Ultron.exe", b"stub")
            mpath = Path(tmp) / "ultron-update-manifest.json"
            manifest = generate_signed_release_manifest("1.4.0", [zpath], Path(tmp) / "k.pem" if False else Path(tmp) / "p", mpath) if False else None
        # Build signed manifest directly
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            priv_file = Path(tmp) / "priv.pem"
            priv_file.write_bytes(priv_pem)
            zpath = Path(tmp) / "Ultron-win64.zip"
            zpath.write_bytes(b"zipbytes")
            mpath = Path(tmp) / "ultron-update-manifest.json"
            generate_signed_release_manifest("1.4.0", [zpath], priv_file, mpath)
            manifest_bytes = mpath.read_bytes()

            routes = {}
            routes["/releases/latest"] = (200, json.dumps({"tag_name": "v2.0.0-beta.1", "prerelease": True, "assets": []}).encode(), "application/json")
            routes["/releases"] = (
                200,
                json.dumps(
                    [
                        {"tag_name": "v2.0.0", "draft": True, "prerelease": False, "assets": []},
                        {"tag_name": "v1.5.0", "draft": False, "prerelease": True, "assets": []},
                        {
                            "tag_name": "v1.4.0",
                            "draft": False,
                            "prerelease": False,
                            "html_url": "https://github.com/mohammadfawazgoat/Ultron/releases/tag/v1.4.0",
                            "assets": [
                                {"name": "ultron-update-manifest.json", "browser_download_url": "__BASE__/ultron-update-manifest.json"},
                                {"name": "Ultron-win64.zip", "browser_download_url": "__BASE__/Ultron-win64.zip"},
                            ],
                        },
                    ]
                ).encode(),
                "application/json",
            )
            routes["/ultron-update-manifest.json"] = (200, manifest_bytes, "application/json")
            routes["/Ultron-win64.zip"] = (200, zpath.read_bytes(), "application/zip")

            with _FixtureHTTPServer(routes) as srv:
                base = f"http://127.0.0.1:{srv.port}"
                routes["/releases"] = (routes["/releases"][0], routes["/releases"][1].replace(b"__BASE__", base.encode()), routes["/releases"][2])
                res = check_for_update(
                    current_version="1.3.0",
                    api_url=f"{base}/releases/latest",
                    public_key_pem=pub_pem,
                    allow_localhost_test=True,
                )
            self.assertTrue(res.update_available, res.error)
            self.assertEqual(res.latest_version, "1.4.0")
            self.assertEqual(res.asset.name, "Ultron-win64.zip")

    def test_full_swap_restart_rollback_and_userdata_preservation_with_real_helper(self) -> None:
        if sys.platform != "win32":
            self.skipTest("Windows helper update/rollback test")

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            data_dir = root / "appdata"
            install_dir = root / "UltronApp"
            install_dir.mkdir(parents=True)

            # Seed persistent user data (settings, API key, memory DB, custom capability)
            with mock.patch.dict(os.environ, {"ULTRON_DATA_DIR": str(data_dir)}):
                save_api_key("user-secret-test-key")
                s = load_settings()
                s["tts_voice"] = "bm_lewis"
                save_settings(s)
                mem = MemoryStore()
                mem.add_message("user", "Remember my upgrade test", session_id="default")
                CapabilityRegistry(memory=mem).sync([parse_semver])
                mem.close()

                # Compile tiny self-contained C# PE .exe stubs via Windows built-in csc.exe
                csc_candidates = list(Path(r"C:\Windows\Microsoft.NET\Framework64").glob("v*/csc.exe"))
                if not csc_candidates:
                    self.skipTest("csc.exe not available for compiling lightweight versioned stub exes")
                csc = str(sorted(csc_candidates)[-1])

                def _compile_stub(out_exe: Path, version_text: str, exit_code: int) -> None:
                    cs_file = out_exe.with_suffix(".cs")
                    marker = root / f"launched_{version_text}.txt"
                    cs_file.write_text(
                        f"""using System;
using System.IO;
using System.Threading;
class App {{
    static int Main(string[] args) {{
        string a = string.Join(" ", args);
        if (a.Contains("--self-check")) return 0;
        File.WriteAllText({json.dumps(str(marker))}, "{version_text}|" + a);
        if ({exit_code} != 0) return {exit_code};
        Thread.Sleep(3500);
        return 0;
    }}
}}
""",
                        encoding="utf-8",
                    )
                    subprocess.run([csc, "/nologo", f"/out:{out_exe}", str(cs_file)], check=True, capture_output=True)
                    cs_file.unlink()

                # Stage old v1.2.0 and launch it so it is ACTUALLY RUNNING while helper updates it!
                old_exe = install_dir / "Ultron.exe"
                _compile_stub(old_exe, "1.2.0", 0)
                (install_dir / "old_only.txt").write_text("old", encoding="utf-8")

                # Build valid v1.3.0 zip + signed manifest
                v130_src = root / "v130_build"
                v130_src.mkdir()
                _compile_stub(v130_src / "Ultron.exe", "1.3.0", 0)
                (v130_src / "new_feature.txt").write_text("v1.3.0", encoding="utf-8")
                v130_zip = root / "Ultron-win64-1.3.0.zip"
                with zipfile.ZipFile(v130_zip, "w") as zf:
                    for item in v130_src.iterdir():
                        zf.write(item, item.name)

                # Start running v1.2.0 process (will exit cleanly after 3.5s)
                old_proc = subprocess.Popen([str(old_exe)])
                quit_called: list[bool] = []
                res = launch_staged_update(
                    asset_path=v130_zip,
                    asset_kind="portable_zip",
                    new_version="1.3.0",
                    install_dir=install_dir,
                    current_version="1.2.0",
                    parent_pid=old_proc.pid,
                    run_smoke_check=True,
                    quit_callback=lambda: quit_called.append(True),
                )
                self.assertEqual(res["status"], "installing")
                self.assertEqual(quit_called, [True])
                old_proc.wait(timeout=10)

                # Wait for detached PowerShell helper to swap files and launch v1.3.0
                v130_marker = root / "launched_1.3.0.txt"
                deadline = time.monotonic() + 20.0
                while not v130_marker.exists() and time.monotonic() < deadline:
                    time.sleep(0.25)
                log_file = data_dir / "logs" / "updater.log"
                self.assertTrue(
                    v130_marker.is_file(),
                    f"v1.3.0 never launched after swap. updater.log={log_file.read_text(encoding='utf-8') if log_file.exists() else '<missing>'}",
                )
                self.assertIn("--updated-from=1.2.0", v130_marker.read_text(encoding="utf-8"))
                self.assertTrue((install_dir / "new_feature.txt").is_file())
                self.assertFalse((install_dir / "old_only.txt").exists())

                # Verify user data in %APPDATA%\Ultron was 100% preserved!
                self.assertEqual(get_api_key(), "user-secret-test-key")
                self.assertEqual(load_settings()["tts_voice"], "bm_lewis")
                mem_check = MemoryStore()
                msgs = mem_check.get_recent_messages(limit=5)
                self.assertTrue(any("Remember my upgrade test" in m["content"] for m in msgs))
                caps = CapabilityRegistry(memory=mem_check).list(query="parse_semver")
                self.assertEqual(len(caps), 1)
                mem_check.close()

                # Verify startup notice when running v1.3.0
                with mock.patch("core.updater.APP_VERSION", "1.3.0"):
                    notice = record_startup_boot_result(updated_from="1.2.0")
                self.assertIn("1.3.0", notice or "")

                # Wait for v1.3.0 stub process to finish before testing ROLLBACK with broken v1.4.0!
                time.sleep(3.8)
                v140_src = root / "v140_bad"
                v140_src.mkdir()
                _compile_stub(v140_src / "Ultron.exe", "1.4.0", 42)  # passes --self-check (0), crashes on startup (42)!
                v140_zip = root / "Ultron-win64-1.4.0.zip"
                with zipfile.ZipFile(v140_zip, "w") as zf:
                    zf.write(v140_src / "Ultron.exe", "Ultron.exe")

                v130_marker.unlink(missing_ok=True)
                launch_staged_update(
                    asset_path=v140_zip,
                    asset_kind="portable_zip",
                    new_version="1.4.0",
                    install_dir=install_dir,
                    current_version="1.3.0",
                    parent_pid=0,
                    run_smoke_check=True,
                )
                # Helper swaps v1.4.0, sees exit code 42 within 3s, restores v1.3.0, and relaunches v1.3.0!
                deadline2 = time.monotonic() + 20.0
                while (not v130_marker.exists() or not (install_dir / "new_feature.txt").is_file()) and time.monotonic() < deadline2:
                    time.sleep(0.25)
                self.assertTrue((install_dir / "new_feature.txt").is_file(), "Rollback did not restore v1.3.0 files")
                self.assertTrue(v130_marker.is_file(), "Rollback did not relaunch v1.3.0")

                # Verify rollback state blocks infinite retry loop
                with mock.patch("core.updater.APP_VERSION", "1.3.0"):
                    rb_notice = record_startup_boot_result()
                self.assertIn("rolled back", (rb_notice or "").lower())
                skip_loop, _ = should_skip_auto_update(load_update_state(), candidate_version="1.4.0")
                self.assertTrue(skip_loop)
                time.sleep(3.8)


if __name__ == "__main__":
    unittest.main()
