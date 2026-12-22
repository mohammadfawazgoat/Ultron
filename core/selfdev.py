"""Isolated, auditable self-development primitives for Ultron.

Generated code is written to a Git worktree, never directly to the running
checkout. Promotion is a separate, confirmation-gated operation.
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from core.paths import get_selfdev_dir

EDITABLE_ROOTS = frozenset({"core", "tools", "voice", "tests"})
PROTECTED_PATHS = frozenset(
    {
        "core/safety.py",
        "core/paths.py",
        "core/selfdev.py",
        "core/coding_providers.py",
        "core/dev_changelog.py",
        "core/improvement.py",
        "core/updater.py",
        "core/version.py",
        "tools/self_engineer.py",
        "tools/dependency_manager.py",
        "tools/code_runner.py",
        "tools/file_ops.py",
        "tools/app_control.py",
        "tools/system_ops.py",
        "main.py",
        "requirements.txt",
        "scripts/self_rebuild.ps1",
    }
)
NEW_TOOL_ALLOWED_IMPORTS = frozenset(
    {
        "__future__", "typing", "typing_extensions", "collections", "contextlib", "copy",
        "dataclasses", "datetime", "calendar", "json", "math", "re", "statistics", "enum",
        "time", "decimal", "functools", "itertools", "logging", "csv", "io", "urllib",
        "urllib3", "sqlite3", "html", "xml", "hashlib", "base64", "binascii", "struct",
        "uuid", "random", "string", "textwrap", "difflib", "fnmatch", "mimetypes", "pprint",
        "inspect", "ipaddress", "codecs", "unicodedata", "zlib", "asyncio", "concurrent",
        "threading", "queue", "gzip", "zipfile", "tarfile", "toml", "tomllib", "shlex",
        "webbrowser", "tkinter", "psutil", "pydantic", "numpy", "scipy", "matplotlib",
        "sympy", "PIL", "httpx", "requests", "aiohttp", "bs4", "lxml", "openpyxl", "pandas",
        "xlrd", "xlwt", "pptx", "docx", "pypdf", "pdf2docx", "fitz", "pdfplumber", "reportlab",
        "fpdf", "yt_dlp", "pytube", "pytubefix", "ddgs", "duckduckgo_search", "playwright",
        "selenium", "browser_cookie3", "pyautogui", "pyperclip", "pygame", "qrcode",
        "pytesseract", "markdown", "yaml", "cv2", "moviepy", "faster_whisper", "sounddevice",
        "soundfile", "google", "openai", "anthropic", "jinja2", "tabulate", "rich",
        "colorama", "fastapi", "flask", "uvicorn", "screeninfo", "pycaw", "core", "tools",
    }
)
NEW_TOOL_FORBIDDEN_CALLS = frozenset(
    {"eval", "exec", "__import__", "system", "popen", "startfile", "unlink", "rmdir", "remove", "rmtree"}
)
MAX_SOURCE_BYTES = 160_000
_CHANGE_ID_RE = re.compile(r"^[a-f0-9]{12}$")


def _file_sha256(path: Path) -> str:
    """Return hex SHA-256 digest of a file, or empty string if missing."""
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return ""


class SelfDevError(RuntimeError):
    """Raised when a self-development operation violates its safety contract."""


@dataclass(frozen=True)
class SourceRecord:
    path: str
    summary: str
    imports: tuple[str, ...]
    symbols: tuple[str, ...]
    line_count: int


class SourceIndex:
    """Static source index for backend files; it never imports project modules."""

    def __init__(self, repo_root: Path) -> None:
        self.repo_root = repo_root.resolve()
        self.records: list[SourceRecord] = []
        self.parse_errors: list[str] = []

    def build(self) -> "SourceIndex":
        paths = _tracked_backend_python_files(self.repo_root)
        records: list[SourceRecord] = []
        errors: list[str] = []
        for path in paths:
            try:
                source = path.read_text(encoding="utf-8")
                tree = ast.parse(source, filename=str(path))
                module_doc = ast.get_docstring(tree) or ""
                imports: set[str] = set()
                symbols: list[str] = []
                for node in ast.walk(tree):
                    if isinstance(node, ast.Import):
                        imports.update(alias.name for alias in node.names)
                    elif isinstance(node, ast.ImportFrom):
                        if node.module:
                            imports.add("." * node.level + node.module)
                        elif node.level:
                            imports.add("." * node.level)
                for node in tree.body:
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                        symbols.append(f"{node.name}@{node.lineno}")
                records.append(
                    SourceRecord(
                        path=path.relative_to(self.repo_root).as_posix(),
                        summary=(module_doc.splitlines()[0] if module_doc else ""),
                        imports=tuple(sorted(imports)),
                        symbols=tuple(symbols),
                        line_count=len(source.splitlines()),
                    )
                )
            except (OSError, UnicodeError, SyntaxError) as exc:
                errors.append(f"{path.relative_to(self.repo_root).as_posix()}: {exc}")
        self.records = records
        self.parse_errors = errors
        return self

    def summary(self, limit: int = 120) -> str:
        if not self.records:
            self.build()
        lines = ["Ultron backend source map (static AST scan; no modules imported):"]
        for record in self.records[: max(1, min(300, limit))]:
            lines.append(f"- {record.path} ({record.line_count} lines): {record.summary}")
            if record.symbols:
                lines.append("  symbols: " + ", ".join(record.symbols[:24]))
            project_imports = [
                item for item in record.imports
                if item.split(".", 1)[0] in {"core", "tools", "voice"}
            ]
            if project_imports:
                lines.append("  project imports: " + ", ".join(project_imports[:16]))
        if self.parse_errors:
            lines.append("Parse warnings: " + " | ".join(self.parse_errors[:8]))
        return "\n".join(lines)

    def search(self, query: str, limit: int = 30) -> list[str]:
        needle = query.strip().casefold()
        if not needle:
            return []
        results: list[str] = []
        for path in _tracked_backend_python_files(self.repo_root):
            try:
                for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                    if needle in line.casefold():
                        results.append(
                            f"{path.relative_to(self.repo_root).as_posix()}:{number}: {line.strip()[:240]}"
                        )
                        if len(results) >= max(1, min(100, limit)):
                            return results
            except (OSError, UnicodeError):
                continue
        return results


class SelfDevelopmentStore:
    """Owns isolated Git worktrees and validated self-change lifecycle records."""

    def __init__(self, repo_root: Path, data_root: Path | None = None) -> None:
        self.repo_root = repo_root.resolve()
        self.data_root = (data_root or get_selfdev_dir()).resolve()
        self.worktrees_dir = self.data_root / "worktrees"
        self.changes_dir = self.data_root / "changes"

    def _hooks_dir(self) -> Path:
        path = self.data_root / "disabled-git-hooks"
        path.mkdir(parents=True, exist_ok=True)
        return path.resolve()

    @staticmethod
    def _git(root: Path, *args: str, timeout: int = 60) -> str:
        proc = subprocess.run(
            ["git", *args],
            cwd=str(root),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout).strip()[-2000:]
            raise SelfDevError(f"git {' '.join(args[:3])} failed: {detail}")
        return proc.stdout.strip()

    def _record_path(self, change_id: str) -> Path:
        if not _CHANGE_ID_RE.fullmatch(change_id):
            raise SelfDevError("Invalid self-change ID.")
        return self.changes_dir / f"{change_id}.json"

    def _save(self, record: dict[str, Any]) -> None:
        self.changes_dir.mkdir(parents=True, exist_ok=True)
        dest = self._record_path(str(record["change_id"]))
        temp = dest.with_suffix(".json.tmp")
        temp.write_text(json.dumps(record, indent=2), encoding="utf-8")
        os.replace(temp, dest)

    def get(self, change_id: str) -> dict[str, Any]:
        path = self._record_path(change_id)
        if not path.is_file():
            raise SelfDevError(f"Self-change '{change_id}' was not found.")
        record = json.loads(path.read_text(encoding="utf-8"))
        workspace = Path(record["workspace"]).resolve()
        if self.worktrees_dir.resolve() not in workspace.parents:
            raise SelfDevError("Stored workspace escaped the self-development directory.")
        return record

    def list_changes(self) -> list[dict[str, Any]]:
        self.changes_dir.mkdir(parents=True, exist_ok=True)
        items: list[dict[str, Any]] = []
        for path in sorted(self.changes_dir.glob("*.json"), reverse=True):
            try:
                record = json.loads(path.read_text(encoding="utf-8"))
                items.append(
                    {
                        "change_id": record.get("change_id", path.stem),
                        "request": record.get("request", ""),
                        "plan": record.get("plan", ""),
                        "status": record.get("status", "unknown"),
                        "created_at": record.get("created_at", ""),
                        "files": record.get("files", []),
                    }
                )
            except (OSError, json.JSONDecodeError):
                continue
        return items[:50]

    def create(self, request: str) -> dict[str, Any]:
        if not (self.repo_root / ".git").exists() and not (self.repo_root / ".git").is_file():
            raise SelfDevError("Self-development requires a Git checkout; packaged-only installs are read-only.")
        top = Path(self._git(self.repo_root, "rev-parse", "--show-toplevel")).resolve()
        if top != self.repo_root:
            raise SelfDevError("Resolved source path is not the Git repository root.")
        dirty = self._git(self.repo_root, "status", "--porcelain")
        if dirty:
            raise SelfDevError(
                "The source checkout has uncommitted changes. Commit or stash them before staging a self-change."
            )

        base_sha = self._git(self.repo_root, "rev-parse", "HEAD")
        change_id = uuid.uuid4().hex[:12]
        branch = f"ultron/selfdev-{change_id}"
        workspace = (self.worktrees_dir / change_id).resolve()
        self.worktrees_dir.mkdir(parents=True, exist_ok=True)
        self._git(
            self.repo_root,
            "-c",
            f"core.hooksPath={self._hooks_dir()}",
            "worktree",
            "add",
            "-b",
            branch,
            str(workspace),
            base_sha,
            timeout=120,
        )
        record: dict[str, Any] = {
            "change_id": change_id,
            "request": request.strip(),
            "plan": "",
            "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "status": "draft",
            "base_sha": base_sha,
            "branch": branch,
            "workspace": str(workspace),
            "files": [],
            "base_hashes": {},
            "candidate_hashes": {},
            "dependencies": [],
            "validation": None,
            "commit_sha": None,
            "promoted_sha": None,
            "rollback_sha": None,
        }
        self._save(record)
        return record

    def _record_file_hash(self, record: dict[str, Any], rel: str, target: Path) -> None:
        base_hashes = dict(record.get("base_hashes") or {})
        if rel not in base_hashes:
            src_path = (self.repo_root / rel).resolve()
            base_hashes[rel] = _file_sha256(src_path)
        cand_hashes = dict(record.get("candidate_hashes") or {})
        cand_hashes[rel] = _file_sha256(target)
        record["base_hashes"] = base_hashes
        record["candidate_hashes"] = cand_hashes

    def verify_no_concurrent_edits(self, change_id: str) -> list[str]:
        """Detect files edited in the live repo or externally modified since staging."""
        record = self.get(change_id)
        base_hashes = dict(record.get("base_hashes") or {})
        conflicts: list[str] = []
        for rel, recorded_hash in base_hashes.items():
            live_hash = _file_sha256((self.repo_root / rel).resolve())
            if live_hash != recorded_hash:
                conflicts.append(
                    f"{rel}: live checkout hash changed ({recorded_hash[:10]} -> {live_hash[:10]})"
                )
        return conflicts

    def record_dependency_declaration(
        self, change_id: str, package: str, status: str, version: str = ""
    ) -> dict[str, Any]:
        """Track package requirements verified/installed inside a candidate development run."""
        record = self.get(change_id)
        deps = [d for d in (record.get("dependencies") or []) if isinstance(d, dict)]
        norm = package.strip().lower()
        deps = [d for d in deps if str(d.get("package", "")).strip().lower() != norm]
        deps.append(
            {
                "package": package.strip(),
                "version": version.strip(),
                "status": status.strip(),
                "recorded_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            }
        )
        record["dependencies"] = deps
        self._save(record)
        return record

    def set_plan(self, change_id: str, plan: str) -> None:
        """Persist a concise AI-generated requirement breakdown for the candidate."""
        record = self.get(change_id)
        record["plan"] = plan.strip()[:4000]
        self._save(record)

    def editable_path(
        self,
        change_id: str,
        relative_path: str,
        allow_new_tool: bool = False,
        allow_new_test: bool = False,
        allow_new_core: bool = False,
    ) -> Path:
        record = self.get(change_id)
        rel = relative_path.replace("\\", "/").strip().lstrip("/")
        if not rel or ".." in Path(rel).parts:
            raise SelfDevError("Use a safe repository-relative source path.")
        parts = Path(rel).parts
        if not parts or parts[0] not in EDITABLE_ROOTS:
            raise SelfDevError("Self-development is limited to backend core/, tools/, voice/, and tests/ files. UI, themes, and build files are read-only.")
        if rel in PROTECTED_PATHS:
            raise SelfDevError(f"'{rel}' is safety-critical and cannot be self-modified.")
        if len(parts) != 2 or not rel.endswith(".py"):
            raise SelfDevError("Self-development edits only top-level backend Python modules.")
        target = (Path(record["workspace"]) / rel).resolve()
        workspace = Path(record["workspace"]).resolve()
        if workspace not in target.parents:
            raise SelfDevError("Target path escapes the isolated worktree.")
        if target.is_symlink():
            raise SelfDevError("Symlink edits are not allowed.")
        can_create_tool = allow_new_tool and parts[0] == "tools"
        can_create_test = allow_new_test and parts[0] == "tests"
        can_create_core = allow_new_core and parts[0] == "core"
        if not target.exists() and not (can_create_tool or can_create_test or can_create_core):
            raise SelfDevError("New files are limited to typed modules under tools/, core/, or tests under tests/.")
        return target

    def apply_patch(
        self,
        change_id: str,
        relative_path: str,
        search: str,
        replace: str,
        expected_sha256: str = "",
    ) -> str:
        record = self.get(change_id)
        if record.get("status") not in {"draft", "staged", "validated", "failed"}:
            raise SelfDevError("This change is no longer editable.")
        rel = Path(relative_path.replace("\\", "/").strip().lstrip("/")).as_posix()
        conflicts = self.verify_no_concurrent_edits(change_id)
        if any(c.startswith(f"{rel}:") for c in conflicts):
            raise SelfDevError(f"Concurrent modification detected in live checkout for {rel}; refusing to overwrite.")
        target = self.editable_path(change_id, relative_path)
        if not target.is_file():
            raise SelfDevError(f"Candidate file '{relative_path}' does not exist in the isolated worktree.")
        if target.stat().st_size > MAX_SOURCE_BYTES:
            raise SelfDevError("Candidate file is too large to patch safely.")
        if expected_sha256 and _file_sha256(target) != expected_sha256.strip():
            raise SelfDevError(f"Concurrent modification detected in candidate file {rel}; re-read before patching.")
        self._record_file_hash(record, rel, target)
        source = target.read_text(encoding="utf-8")
        count = source.count(search)
        if not search or count != 1:
            raise SelfDevError(f"Expected exactly one matching patch anchor; found {count}.")
        updated = source.replace(search, replace, 1)
        target.write_text(updated, encoding="utf-8")
        files = sorted(set(record.get("files", [])) | {rel})
        record["candidate_hashes"][rel] = _file_sha256(target)
        record.update(status="draft", files=files, validation=None, commit_sha=None)
        self._save(record)
        return f"Staged isolated change to {rel}; live source is untouched."

    def apply_multi_patch(
        self,
        change_id: str,
        relative_path: str,
        patches: list[dict[str, str]],
        expected_sha256: str = "",
    ) -> str:
        """Atomically apply multiple search/replace hunks to one editable candidate file."""
        if not patches:
            raise SelfDevError("At least one patch hunk is required.")
        record = self.get(change_id)
        if record.get("status") not in {"draft", "staged", "validated", "failed"}:
            raise SelfDevError("This change is no longer editable.")
        rel = Path(relative_path.replace("\\", "/").strip().lstrip("/")).as_posix()
        conflicts = self.verify_no_concurrent_edits(change_id)
        if any(c.startswith(f"{rel}:") for c in conflicts):
            raise SelfDevError(f"Concurrent modification detected in live checkout for {rel}; refusing to overwrite.")
        target = self.editable_path(change_id, relative_path)
        if not target.is_file():
            raise SelfDevError(f"Candidate file '{relative_path}' does not exist in the isolated worktree.")
        if target.stat().st_size > MAX_SOURCE_BYTES:
            raise SelfDevError("Candidate file is too large to patch safely.")
        if expected_sha256 and _file_sha256(target) != expected_sha256.strip():
            raise SelfDevError(f"Concurrent modification detected in candidate file {rel}; re-read before patching.")
        self._record_file_hash(record, rel, target)
        updated = target.read_text(encoding="utf-8")
        for idx, hunk in enumerate(patches, 1):
            search = str(hunk.get("search", ""))
            replace = str(hunk.get("replace", ""))
            count = updated.count(search)
            if not search or count != 1:
                raise SelfDevError(f"Hunk #{idx} for {rel}: expected exactly 1 match, found {count}.")
            updated = updated.replace(search, replace, 1)
        target.write_text(updated, encoding="utf-8")
        files = sorted(set(record.get("files", [])) | {rel})
        record["candidate_hashes"][rel] = _file_sha256(target)
        record.update(status="draft", files=files, validation=None, commit_sha=None)
        self._save(record)
        return f"Staged {len(patches)} isolated patch hunk(s) to {rel}; live source is untouched."

    def add_core_module(self, change_id: str, relative_path: str, content: str) -> str:
        """Create a new typed backend helper module under core/ in the isolated worktree."""
        record = self.get(change_id)
        if record.get("status") not in {"draft", "staged", "validated", "failed"}:
            raise SelfDevError("This change is no longer editable.")
        target = self.editable_path(change_id, relative_path, allow_new_core=True)
        if target.exists():
            raise SelfDevError("Core module already exists in the candidate branch; use a patch instead.")
        if len(content.encode("utf-8")) > MAX_SOURCE_BYTES:
            raise SelfDevError("New core module exceeds the source size limit.")
        rel = Path(relative_path.replace("\\", "/")).as_posix()
        self._record_file_hash(record, rel, target)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        record["candidate_hashes"][rel] = _file_sha256(target)
        record.update(status="draft", files=sorted(set(record.get("files", [])) | {rel}), validation=None, commit_sha=None)
        self._save(record)
        return f"Created isolated core helper {rel}; live source is untouched."

    def add_tool_module(self, change_id: str, relative_path: str, content: str) -> str:
        record = self.get(change_id)
        if record.get("status") not in {"draft", "staged", "validated", "failed"}:
            raise SelfDevError("This change is no longer editable.")
        target = self.editable_path(change_id, relative_path, allow_new_tool=True)
        if target.exists():
            raise SelfDevError("New tool module already exists in the candidate branch; use a patch instead.")
        if len(content.encode("utf-8")) > MAX_SOURCE_BYTES:
            raise SelfDevError("New tool module exceeds the source size limit.")
        rel = Path(relative_path.replace("\\", "/")).as_posix()
        self._record_file_hash(record, rel, target)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        record["candidate_hashes"][rel] = _file_sha256(target)
        record.update(status="draft", files=sorted(set(record.get("files", [])) | {rel}), validation=None, commit_sha=None)
        self._save(record)
        return f"Created isolated backend tool {rel}; live source is untouched."

    def add_test_module(self, change_id: str, relative_path: str, content: str) -> str:
        """Add a candidate unit-test module; it only executes later after explicit approval."""
        record = self.get(change_id)
        if record.get("status") not in {"draft", "staged", "validated", "failed"}:
            raise SelfDevError("This change is no longer editable.")
        target = self.editable_path(change_id, relative_path, allow_new_test=True)
        if Path(relative_path).parts[0] != "tests" or target.exists():
            raise SelfDevError("New test files must be unique modules under tests/.")
        if len(content.encode("utf-8")) > MAX_SOURCE_BYTES:
            raise SelfDevError("Candidate test module exceeds the source size limit.")
        rel = Path(relative_path.replace("\\", "/")).as_posix()
        self._record_file_hash(record, rel, target)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        record["candidate_hashes"][rel] = _file_sha256(target)
        record.update(status="draft", files=sorted(set(record.get("files", [])) | {rel}), validation=None, commit_sha=None)
        self._save(record)
        return f"Added candidate test module {rel}; it will not execute without explicit test approval."

    def _changed_paths(self, record: dict[str, Any]) -> list[str]:
        workspace = Path(record["workspace"])
        tracked = self._git(workspace, "diff", "--name-only", record["base_sha"]).splitlines()
        untracked = self._git(workspace, "ls-files", "--others", "--exclude-standard").splitlines()
        cleaned: set[str] = set()
        for raw in tracked + untracked:
            rel = raw.strip().replace("\\", "/")
            if not rel:
                continue
            parts = rel.split("/")
            if "__pycache__" in parts or ".pytest_cache" in parts or rel.endswith((".pyc", ".pyo")):
                continue
            cleaned.add(rel)
        return sorted(cleaned)

    @staticmethod
    def _validate_new_tool_imports(tree: ast.AST) -> list[str]:
        """Apply a conservative static policy before a new tool can be proposed."""
        errors: list[str] = []
        imported_roots: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported_roots.update(alias.name.split(".", 1)[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported_roots.add(node.module.split(".", 1)[0])
            elif isinstance(node, ast.Call):
                if isinstance(node.func, ast.Name):
                    called = node.func.id
                    if called in (
                        NEW_TOOL_FORBIDDEN_CALLS
                        | {
                            "open",
                            "run_shell_command",
                            "run_python_script",
                            "set_safe_mode",
                            "set_mode",
                            "set_gui_callback",
                            "set_cli_callback",
                            "resolve_confirmation",
                            "resolve_latest",
                            "setattr",
                            "__setattr__",
                            "__getattribute__",
                            "globals",
                            "locals",
                            "vars",
                            "compile",
                        }
                    ):
                        errors.append(f"new tools cannot call privileged operation '{called}' directly")
                elif isinstance(node.func, ast.Attribute):
                    called_attr = node.func.attr.lower()
                    receiver_name = (
                        node.func.value.id.lower()
                        if isinstance(node.func.value, ast.Name)
                        else ""
                    )
                    if called_attr in {
                        "write_text", "write_bytes", "unlink", "rmdir", "remove", "rmtree",
                        "terminate", "kill", "popen", "system", "startfile",
                        "set_safe_mode", "set_mode", "set_gui_callback",
                        "set_cli_callback", "resolve_confirmation", "resolve_latest",
                    } or (receiver_name in {"os", "subprocess", "shutil", "sys"} and called_attr == "run"):
                        errors.append(f"new tools cannot call privileged operation '{called_attr}' directly")
            elif isinstance(node, ast.Attribute) and node.attr in {
                "__dict__", "__globals__", "__builtins__", "safe_mode", "_gui_callback",
                "_cli_callback", "_pending", "_default_gate", "_lock",
            }:
                errors.append(f"new tools cannot access safety-control attribute '{node.attr}'")

        unknown = sorted(imported_roots - NEW_TOOL_ALLOWED_IMPORTS)
        if unknown:
            errors.append(
                "new tools may import only approved stdlib/core/tools modules; disallowed: "
                + ", ".join(unknown)
            )

        for statement in getattr(tree, "body", []):
            if isinstance(statement, (ast.Import, ast.ImportFrom, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    if statement.decorator_list:
                        errors.append(f"function '{statement.name}' cannot use module-load decorators")
                    defaults = list(statement.args.defaults) + [item for item in statement.args.kw_defaults if item is not None]
                    for default in defaults:
                        try:
                            ast.literal_eval(default)
                        except (ValueError, TypeError):
                            errors.append(f"function '{statement.name}' has a non-literal default expression")
                continue
            if isinstance(statement, ast.Pass):
                continue
            if isinstance(statement, ast.If):
                is_type_checking = (
                    (isinstance(statement.test, ast.Name) and statement.test.id == "TYPE_CHECKING")
                    or (isinstance(statement.test, ast.Attribute) and statement.test.attr == "TYPE_CHECKING")
                )
                if is_type_checking:
                    continue
            if isinstance(statement, ast.Try):
                def _safe_try_stmt(sub: ast.stmt) -> bool:
                    if isinstance(sub, (ast.Import, ast.ImportFrom, ast.Pass)):
                        return True
                    if isinstance(sub, (ast.Assign, ast.AnnAssign)) and sub.value is not None:
                        try:
                            ast.literal_eval(sub.value)
                            return True
                        except (ValueError, TypeError):
                            return False
                    return False

                all_stmts = list(statement.body) + list(statement.orelse) + list(statement.finalbody)
                for h in statement.handlers:
                    all_stmts.extend(h.body)
                if all(_safe_try_stmt(s) for s in all_stmts):
                    continue
            if isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Constant) and isinstance(statement.value.value, str):
                continue
            if isinstance(statement, (ast.Assign, ast.AnnAssign)):
                value = statement.value
                try:
                    ast.literal_eval(value)
                    continue
                except (ValueError, TypeError):
                    pass
                if isinstance(value, ast.Call) and isinstance(value.func, ast.Attribute) and value.args:
                    safe_factory = (
                        isinstance(value.func.value, ast.Name)
                        and ((value.func.value.id == "re" and value.func.attr == "compile")
                             or (value.func.value.id == "logging" and value.func.attr == "getLogger"))
                    )
                    if safe_factory:
                        try:
                            ast.literal_eval(value.args[0])
                            continue
                        except (ValueError, TypeError):
                            pass
            errors.append(f"module-level {type(statement).__name__} is not permitted in new tools")
        return sorted(set(errors))

    @staticmethod
    def _validate_tool_annotations(path: Path, source: str) -> list[str]:
        if path.parts[-2] != "tools":
            return []
        try:
            tree = ast.parse(source, filename=str(path))
        except SyntaxError as exc:
            return [f"Syntax error: {exc}"]
        errors: list[str] = []
        for node in tree.body:
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) or node.name.startswith("_"):
                continue
            if not ast.get_docstring(node):
                errors.append(f"Public tool '{node.name}' needs a docstring.")
            args = node.args.posonlyargs + node.args.args + node.args.kwonlyargs
            missing = [arg.arg for arg in args if arg.annotation is None]
            if node.args.vararg and node.args.vararg.annotation is None:
                missing.append("*" + node.args.vararg.arg)
            if node.args.kwarg and node.args.kwarg.annotation is None:
                missing.append("**" + node.args.kwarg.arg)
            if missing or node.returns is None:
                errors.append(f"Public tool '{node.name}' needs complete parameter and return annotations.")
        return errors

    def validate(self, change_id: str, python_exe: Path | None = None) -> dict[str, Any]:
        record = self.get(change_id)
        if record.get("status") not in {"draft", "staged", "validated", "failed"}:
            raise SelfDevError("Only draft or staged changes can be validated.")
        workspace = Path(record["workspace"])
        changed = self._changed_paths(record)
        if not changed:
            raise SelfDevError("Candidate worktree has no changes.")
        errors: list[str] = []
        review_flags: list[str] = []
        for rel in changed:
            try:
                target = self.editable_path(
                    change_id,
                    rel,
                    allow_new_tool=True,
                    allow_new_test=True,
                    allow_new_core=True,
                )
                if not target.is_file() or target.stat().st_size > MAX_SOURCE_BYTES:
                    raise SelfDevError("File is missing or exceeds the source size limit.")
                source = target.read_text(encoding="utf-8")
                if target.suffix == ".py":
                    try:
                        tree = ast.parse(source, filename=str(target))
                    except SyntaxError as exc:
                        errors.append(f"{rel}: {exc}")
                        continue
                    errors.extend(f"{rel}: {message}" for message in self._validate_tool_annotations(target, source))
                    if re.search(r"\b(eval|exec)\s*\(", source):
                        errors.append(f"{rel}: dynamic eval/exec is not permitted in generated code.")
                    is_new_file = subprocess.run(
                        ["git", "cat-file", "-e", f"{record['base_sha']}:{rel}"],
                        cwd=str(workspace), capture_output=True,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    ).returncode != 0
                    if is_new_file and rel.startswith("tools/"):
                        errors.extend(
                            f"{rel}: {message}"
                            for message in self._validate_new_tool_imports(tree)
                        )
                    if re.search(r"\b(subprocess|ctypes|winreg)\b|\bos\.system\s*\(", source):
                        review_flags.append(f"{rel}: uses process/native/system access and requires careful review")
            except SelfDevError as exc:
                errors.append(f"{rel}: {exc}")
            except (OSError, UnicodeError) as exc:
                errors.append(f"{rel}: cannot read candidate: {exc}")

        if errors:
            record.update(status="failed", validation={"errors": errors, "review_flags": review_flags})
            self._save(record)
            return record["validation"]

        interpreter = python_exe or _repo_python(self.repo_root)
        if interpreter is None:
            errors.append("A project Python interpreter was not found; compile validation cannot run.")
        else:
            with tempfile.TemporaryDirectory() as pycache_tmp:
                proc = subprocess.run(
                    [
                        str(interpreter),
                        "-X",
                        f"pycache_prefix={pycache_tmp}",
                        "-m",
                        "compileall",
                        "-f",
                        "-q",
                        "core",
                        "tools",
                        "voice",
                        "tests",
                        "main.py",
                    ],
                    cwd=str(workspace),
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=120,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            if proc.returncode:
                errors.append((proc.stderr or proc.stdout).strip()[-3000:] or "compileall failed")

        validation = {
            "static_checks": ["editable-path allowlist", "AST parse", "generated tool annotations", "compileall"],
            "errors": errors,
            "review_flags": review_flags,
            "changed_files": changed,
            "tests_executed": False,
            "validated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        record.update(status="validated" if not errors else "failed", files=changed, validation=validation)
        self._save(record)
        return validation

    def run_tests(
        self,
        change_id: str,
        safety_gate: Any,
        timeout_seconds: int = 240,
        test_target: str = "",
    ) -> dict[str, Any]:
        """Run repository tests in a candidate worktree after explicit user approval."""
        record = self.get(change_id)
        cleaned_target = test_target.strip().replace("\\", "/")
        if not cleaned_target and record.get("status") != "validated":
            raise SelfDevError("Run static validation successfully before candidate tests.")
        tests_dir = Path(record["workspace"]) / "tests"
        if not tests_dir.is_dir():
            return {"status": "no_tests", "message": "No tests/ directory is present in this repository."}
        if not safety_gate.confirm(
            "selfdev_run_tests",
            f"Run tests for self-change {change_id}",
            details=(
                "Tests execute candidate Python code in an isolated Git worktree. "
                "They do not run in an OS-level sandbox and can access this user account. "
                "Approve only if you trust the candidate diff.\n\n"
                + self.diff_text(change_id, max_chars=4500)
            ),
        ):
            return {"status": "denied", "change_id": change_id}
        interpreter = _repo_python(self.repo_root)
        if interpreter is None:
            return {"status": "error", "message": "Project Python interpreter not found."}
        workspace = Path(record["workspace"])
        if cleaned_target:
            if not re.fullmatch(r"[A-Za-z0-9_./-]+", cleaned_target) or ".." in Path(cleaned_target).parts:
                return {"status": "error", "message": "Invalid test_target path."}
            cmd = [str(interpreter), "-B", "-m", "unittest", cleaned_target, "-v"]
        else:
            cmd = [str(interpreter), "-B", "-m", "unittest", "discover", "-s", "tests", "-v"]
        proc = subprocess.run(
            cmd,
            cwd=str(workspace), stdin=subprocess.DEVNULL, capture_output=True, text=True,
            timeout=max(10, min(600, int(timeout_seconds))),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        output = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()[-6000:]
        validation = record.get("validation") or {}
        validation.update(
            tests_executed=True,
            test_exit_code=proc.returncode,
            test_output=output,
            tests_passed=proc.returncode == 0,
        )
        record["validation"] = validation
        record["status"] = "validated" if proc.returncode == 0 else "failed"
        self._save(record)
        return {
            "status": "passed" if proc.returncode == 0 else "failed",
            "exit_code": proc.returncode,
            "output": output,
        }

    def diff_text(self, change_id: str, max_chars: int = 9000) -> str:
        record = self.get(change_id)
        workspace = Path(record["workspace"])
        commit_sha = record.get("commit_sha")
        if commit_sha:
            paths = [
                line.strip().replace("\\", "/")
                for line in self._git(workspace, "diff-tree", "--no-commit-id", "--name-only", "-r", str(commit_sha)).splitlines()
                if line.strip()
            ]
        else:
            paths = self._changed_paths(record)
        if not paths:
            return "No candidate diff."
        for rel in paths:
            self.editable_path(
                change_id,
                rel,
                allow_new_tool=True,
                allow_new_test=True,
                allow_new_core=True,
            )
        if commit_sha:
            diff = self._git(workspace, "show", "--format=", "--binary", str(commit_sha), timeout=60)
        else:
            add = subprocess.run(
                ["git", "add", "--", *paths], cwd=str(workspace), capture_output=True, text=True,
                timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if add.returncode:
                raise SelfDevError(f"Could not stage candidate diff: {add.stderr.strip()}")
            diff = self._git(workspace, "diff", "--cached", "--binary", timeout=60)
        if len(diff) > max_chars:
            diff = diff[:max_chars] + "\n... diff truncated; inspect candidate branch for full patch."
        return diff

    def commit_candidate(self, change_id: str) -> str:
        record = self.get(change_id)
        if record.get("status") != "validated":
            raise SelfDevError("Run validation successfully before committing the candidate branch.")
        workspace = Path(record["workspace"])
        diff = self.diff_text(change_id)
        if diff == "No candidate diff.":
            raise SelfDevError(diff)
        hook_dir = self._hooks_dir()
        self._git(
            workspace,
            "-c", f"core.hooksPath={hook_dir}",
            "-c", "user.name=Ultron Self-Developer",
            "-c", "user.email=ultron-selfdev@localhost",
            "commit", "-m", f"Self-development: {record['request'][:72]}",
            timeout=120,
        )
        commit_sha = self._git(workspace, "rev-parse", "HEAD")
        record.update(status="awaiting_approval", commit_sha=commit_sha)
        self._save(record)
        return commit_sha

    def check_compatibility(self, change_id: str) -> dict[str, Any]:
        """Inspect candidate metadata, branch history, and concurrent edits before integration."""
        if not (self.repo_root / ".git").exists() and not (self.repo_root / ".git").is_file():
            return {
                "compatible": False,
                "fast_forward": False,
                "reason": "Self-integration requires an editable Git checkout; standalone packaged installs are read-only.",
                "conflicts": [],
                "overlapping_files": [],
                "target_branch": "",
                "current_head": "",
                "base_sha": "",
                "commit_sha": "",
                "working_tree_dirty": False,
            }

        record = self.get(change_id)
        commit_sha = str(record.get("commit_sha") or "").strip()
        branch = str(record.get("branch") or "").strip()
        base_sha = str(record.get("base_sha") or "").strip()
        files = list(record.get("files") or [])

        dirty = bool(self._git(self.repo_root, "status", "--porcelain"))
        current_head = self._git(self.repo_root, "rev-parse", "HEAD")
        target_branch = self._git(self.repo_root, "rev-parse", "--abbrev-ref", "HEAD")
        conflicts = self.verify_no_concurrent_edits(change_id)

        if dirty:
            return {
                "compatible": False,
                "fast_forward": False,
                "reason": "Source checkout has uncommitted local edits; refusing to integrate over a dirty working tree.",
                "conflicts": conflicts,
                "overlapping_files": [],
                "target_branch": target_branch,
                "current_head": current_head,
                "base_sha": base_sha,
                "commit_sha": commit_sha,
                "working_tree_dirty": True,
            }

        if not commit_sha:
            return {
                "compatible": False,
                "fast_forward": False,
                "reason": "Candidate has no committed checkpoint SHA.",
                "conflicts": conflicts,
                "overlapping_files": [],
                "target_branch": target_branch,
                "current_head": current_head,
                "base_sha": base_sha,
                "commit_sha": "",
                "working_tree_dirty": False,
            }

        cat_proc = subprocess.run(
            ["git", "cat-file", "-t", commit_sha],
            cwd=str(self.repo_root),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if cat_proc.returncode != 0 or cat_proc.stdout.strip() != "commit":
            return {
                "compatible": False,
                "fast_forward": False,
                "reason": f"Candidate commit {commit_sha[:12]} is missing from Git object database.",
                "conflicts": conflicts,
                "overlapping_files": [],
                "target_branch": target_branch,
                "current_head": current_head,
                "base_sha": base_sha,
                "commit_sha": commit_sha,
                "working_tree_dirty": False,
            }

        # Verify commit's file hashes still match recorded candidate hashes (LF/CRLF-safe on Windows).
        cand_hashes = dict(record.get("candidate_hashes") or {})
        workspace = Path(record["workspace"])
        for rel in files:
            recorded_cand = cand_hashes.get(rel)
            if not recorded_cand:
                continue
            cand_work_file = (workspace / rel).resolve()
            if cand_work_file.is_file():
                work_raw = _file_sha256(cand_work_file)
                if work_raw != recorded_cand:
                    conflicts.append(
                        f"{rel}: worktree file hash changed unexpectedly ({recorded_cand[:10]} -> {work_raw[:10]})"
                    )
                    continue
            blob_proc = subprocess.run(
                ["git", "show", f"{commit_sha}:{rel}"],
                cwd=str(self.repo_root),
                stdin=subprocess.DEVNULL,
                capture_output=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if blob_proc.returncode == 0:
                raw_blob = hashlib.sha256(blob_proc.stdout).hexdigest()
                if raw_blob != recorded_cand:
                    norm_blob = hashlib.sha256(blob_proc.stdout.replace(b"\r\n", b"\n")).hexdigest()
                    norm_work = (
                        hashlib.sha256(cand_work_file.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
                        if cand_work_file.is_file()
                        else ""
                    )
                    if not (norm_work and norm_blob == norm_work):
                        conflicts.append(
                            f"{rel}: candidate commit hash changed unexpectedly ({recorded_cand[:10]} -> {raw_blob[:10]})"
                        )

        if conflicts:
            return {
                "compatible": False,
                "fast_forward": False,
                "reason": (
                    "Concurrent source changes detected since staging; refusing to overwrite: "
                    + "; ".join(conflicts)
                ),
                "conflicts": conflicts,
                "overlapping_files": [],
                "target_branch": target_branch,
                "current_head": current_head,
                "base_sha": base_sha,
                "commit_sha": commit_sha,
                "working_tree_dirty": False,
            }

        fast_forward = current_head == base_sha
        overlapping_files: list[str] = []
        if not fast_forward and base_sha:
            changed_since_base = {
                line.strip().replace("\\", "/")
                for line in self._git(self.repo_root, "diff", "--name-only", f"{base_sha}..HEAD").splitlines()
                if line.strip()
            }
            overlapping_files = sorted(set(files) & changed_since_base)
            if overlapping_files:
                return {
                    "compatible": False,
                    "fast_forward": False,
                    "reason": (
                        "Destination branch modified files touched by candidate since staging: "
                        + ", ".join(overlapping_files)
                    ),
                    "conflicts": conflicts,
                    "overlapping_files": overlapping_files,
                    "target_branch": target_branch,
                    "current_head": current_head,
                    "base_sha": base_sha,
                    "commit_sha": commit_sha,
                    "working_tree_dirty": False,
                }
            # Non-destructive conflict check using git merge-tree --write-tree when available.
            mt = subprocess.run(
                ["git", "merge-tree", "--write-tree", current_head, commit_sha],
                cwd=str(self.repo_root),
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if mt.returncode != 0:
                return {
                    "compatible": False,
                    "fast_forward": False,
                    "reason": f"Candidate merge conflict precheck failed on {branch or commit_sha[:12]}: {(mt.stderr or mt.stdout).strip()[:400]}",
                    "conflicts": conflicts,
                    "overlapping_files": overlapping_files,
                    "target_branch": target_branch,
                    "current_head": current_head,
                    "base_sha": base_sha,
                    "commit_sha": commit_sha,
                    "working_tree_dirty": False,
                }

        return {
            "compatible": True,
            "fast_forward": fast_forward,
            "reason": "Clean fast-forward ready." if fast_forward else "Clean non-overlapping merge ready.",
            "conflicts": [],
            "overlapping_files": [],
            "target_branch": target_branch,
            "current_head": current_head,
            "base_sha": base_sha,
            "commit_sha": commit_sha,
            "working_tree_dirty": False,
        }

    def _git_revert_commit(self, commit: str) -> str:
        """Revert either a linear commit or a two-parent merge commit cleanly on HEAD."""
        parents_line = self._git(self.repo_root, "rev-list", "--parents", "-n", "1", commit)
        parent_count = max(0, len(parents_line.split()) - 1)
        args = [
            "-c", "user.name=Ultron Self-Developer",
            "-c", "user.email=ultron-selfdev@localhost",
            "-c", f"core.hooksPath={self._hooks_dir()}",
            "revert",
            "--no-edit",
        ]
        if parent_count > 1:
            args.extend(["-m", "1"])
        args.append(commit)
        self._git(self.repo_root, *args, timeout=120)
        return self._git(self.repo_root, "rev-parse", "HEAD")

    def promote(self, change_id: str, safety_gate: Any) -> dict[str, Any]:
        record = self.get(change_id)
        if record.get("status") != "awaiting_approval" or not record.get("commit_sha"):
            raise SelfDevError("This change is not validated and ready for approval.")
        compat = self.check_compatibility(change_id)
        if not compat.get("compatible"):
            raise SelfDevError(str(compat.get("reason") or "Candidate is not compatible with destination checkout."))

        diff = self.diff_text(change_id, max_chars=6500)
        deps_text = ", ".join(record.get("dependencies") or []) or "none"
        if not safety_gate.confirm(
            "self_promote_code",
            f"Promote validated self-change {change_id}",
            details=(
                f"Request: {record['request']}\n"
                f"Branch: {record['branch']} -> {compat['target_branch']}\n"
                f"Candidate Commit: {record.get('commit_sha')}\n"
                f"Dependencies: {deps_text}\n\n{diff}"
            ),
        ):
            record.update(status="awaiting_approval", last_decision="denied")
            self._save(record)
            return {"status": "denied", "change_id": change_id}

        merge_target = str(record.get("branch") or record.get("commit_sha"))
        try:
            if compat.get("fast_forward", True):
                self._git(
                    self.repo_root,
                    "-c", f"core.hooksPath={self._hooks_dir()}",
                    "merge", "--ff-only", merge_target, timeout=120,
                )
                merge_strategy = "ff-only"
            else:
                self._git(
                    self.repo_root,
                    "-c", "user.name=Ultron Self-Developer",
                    "-c", "user.email=ultron-selfdev@localhost",
                    "-c", f"core.hooksPath={self._hooks_dir()}",
                    "merge", "--no-ff", "-m",
                    f"Integrate self-development candidate {change_id}: {record['request'][:64]}",
                    merge_target, timeout=120,
                )
                merge_strategy = "no-ff"
        except SelfDevError:
            subprocess.run(
                ["git", "merge", "--abort"],
                cwd=str(self.repo_root),
                capture_output=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            raise

        promoted_sha = self._git(self.repo_root, "rev-parse", "HEAD")
        record.update(
            status="promoted",
            last_decision="approved",
            candidate_commit=record.get("commit_sha"),
            promoted_sha=promoted_sha,
            merge_strategy=merge_strategy,
            target_branch=compat.get("target_branch", ""),
            promoted_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        )
        self._save(record)
        return {
            "status": "promoted",
            "change_id": change_id,
            "commit": promoted_sha,
            "candidate_commit": record.get("commit_sha"),
            "merge_strategy": merge_strategy,
            "target_branch": compat.get("target_branch", ""),
            "files": record.get("files", []),
        }

    def revert_failed_integration(
        self,
        change_id: str,
        *,
        promoted_sha: str = "",
        reason: str = "",
    ) -> dict[str, Any]:
        """Transactionally revert an approved promotion after post-integration activation failure."""
        record = self.get(change_id)
        commit = promoted_sha.strip() or str(record.get("promoted_sha") or "").strip()
        if not commit:
            raise SelfDevError("Cannot revert failed integration without a promoted commit SHA.")
        if self._git(self.repo_root, "status", "--porcelain"):
            raise SelfDevError("Source checkout has local edits; refusing automatic revert over uncommitted files.")
        is_ancestor = subprocess.run(
            ["git", "merge-base", "--is-ancestor", commit, "HEAD"],
            cwd=str(self.repo_root),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if is_ancestor.returncode != 0:
            raise SelfDevError("Promoted commit is not an ancestor of HEAD; cannot auto-revert safely.")
        rollback_sha = self._git_revert_commit(commit)
        record.update(
            status="rolled_back",
            rollback_sha=rollback_sha,
            rollback_reason=reason[:1000],
            rolled_back_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        )
        self._save(record)
        return {
            "status": "rolled_back",
            "change_id": change_id,
            "reverted_commit": commit,
            "commit": rollback_sha,
            "reason": reason,
        }

    def rollback(self, change_id: str, safety_gate: Any) -> dict[str, Any]:
        record = self.get(change_id)
        commit = record.get("promoted_sha")
        if record.get("status") != "promoted" or not commit:
            raise SelfDevError("Only promoted self-changes can be rolled back.")
        if self._git(self.repo_root, "status", "--porcelain"):
            raise SelfDevError("Source checkout has local edits; refusing to rollback over them.")
        is_ancestor = subprocess.run(
            ["git", "merge-base", "--is-ancestor", commit, "HEAD"], cwd=str(self.repo_root),
            stdin=subprocess.DEVNULL, capture_output=True, text=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if is_ancestor.returncode != 0:
            raise SelfDevError("Promoted commit is not an ancestor of the current branch; rollback needs manual review.")
        if not safety_gate.confirm(
            "self_rollback_code",
            f"Rollback promoted self-change {change_id}",
            details=f"Revert commit {commit}\nOriginal request: {record['request']}",
        ):
            return {"status": "denied", "change_id": change_id}
        rollback_sha = self._git_revert_commit(str(commit))
        record.update(
            status="rolled_back",
            rollback_sha=rollback_sha,
            rolled_back_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        )
        self._save(record)
        return {"status": "rolled_back", "change_id": change_id, "commit": rollback_sha}

    def cleanup_empty_draft(self, change_id: str) -> None:
        """Silently remove an empty uncommitted draft worktree so failed planning does not leak branches."""
        record = self.get(change_id)
        if record.get("status") != "draft" or record.get("files"):
            return
        workspace = Path(record["workspace"])
        try:
            if workspace.exists():
                self._git(self.repo_root, "worktree", "remove", "--force", str(workspace), timeout=60)
        except Exception:
            pass
        try:
            self._git(self.repo_root, "branch", "-D", record["branch"], timeout=30)
        except Exception:
            pass
        record.update(status="discarded")
        self._save(record)

    def discard(self, change_id: str, safety_gate: Any) -> dict[str, Any]:
        record = self.get(change_id)
        if record.get("status") in {"promoted", "rolled_back"}:
            raise SelfDevError("Promoted changes are retained in Git history; use rollback instead.")
        if not safety_gate.confirm(
            "self_discard_candidate",
            f"Discard isolated self-change {change_id}",
            details=f"Remove worktree {record['workspace']} and branch {record['branch']}.",
        ):
            return {"status": "denied", "change_id": change_id}
        workspace = Path(record["workspace"])
        self._git(self.repo_root, "worktree", "remove", "--force", str(workspace), timeout=120)
        self._git(self.repo_root, "branch", "-D", record["branch"])
        record.update(status="discarded")
        self._save(record)
        return {"status": "discarded", "change_id": change_id}


def _repo_python(repo_root: Path) -> Path | None:
    candidates = (
        repo_root / ".venv" / "Scripts" / "python.exe",
        repo_root / ".venv" / "bin" / "python",
        Path(sys.executable),
    )
    return next((candidate for candidate in candidates if candidate.is_file()), None)


def _tracked_backend_python_files(repo_root: Path) -> list[Path]:
    try:
        proc = subprocess.run(
            ["git", "ls-files", "--", "core", "tools", "voice", "tests", "main.py"],
            cwd=str(repo_root), capture_output=True, text=True, timeout=30,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if proc.returncode == 0:
            return [
                (repo_root / line).resolve()
                for line in proc.stdout.splitlines()
                if line.endswith(".py") and (repo_root / line).is_file()
            ]
    except (OSError, subprocess.SubprocessError):
        pass
    return sorted(
        path for root in ("core", "tools", "voice", "tests")
        for path in (repo_root / root).rglob("*.py")
        if "__pycache__" not in path.parts
    ) + ([repo_root / "main.py"] if (repo_root / "main.py").is_file() else [])


def validate_editable_relative_path(relative_path: str, allow_new_tool: bool = False) -> str:
    """Validate the self-development file allowlist and return canonical relative path."""
    rel = relative_path.replace("\\", "/").strip().lstrip("/")
    parts = Path(rel).parts
    if not rel or ".." in parts or len(parts) != 2 or not rel.endswith(".py"):
        raise SelfDevError("Only top-level backend Python modules may be self-modified.")
    if parts[0] not in EDITABLE_ROOTS:
        raise SelfDevError("The HUD, QML, themes, shaders, build files, and user data are read-only to self-development.")
    if rel in PROTECTED_PATHS:
        raise SelfDevError(f"Safety-critical file '{rel}' is protected from autonomous edits.")
    return Path(*parts).as_posix()
