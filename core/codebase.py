"""Static AST-based codebase intelligence, dependency graph, and targeted retrieval.

Inspects Ultron source files statically (never importing or executing candidate
code), maintains an incrementally refreshed module/symbol index keyed by file
modification timestamps, maps module dependencies and reverse dependents, detects
unresolved imports, and exposes targeted retrieval for LLM reasoning.
"""

from __future__ import annotations

import ast
import importlib.util
import re
import sys
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from core.paths import get_bundle_dir, get_source_repo_dir

_SCAN_DIRS = ("core", "tools", "voice", "tests", "ui", "themes", "scripts")
_ROOT_FILES = ("main.py", "ultron.spec", "requirements.txt", "installer.iss", "README.md", "GEMINI.md")
_PYTHON_SCAN_DIRS = ("core", "tools", "voice", "tests", "ui")
_IGNORED_PARTS = frozenset({"__pycache__", ".venv", ".git", "build", "build_new", "dist", "dist_new", ".pytest_cache"})
_STDLIB_MODULES: frozenset[str] = getattr(sys, "stdlib_module_names", frozenset())

_SUBSYSTEM_RULES: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("entry_point", "Application Entry Point & CLI/Desktop Loop", ("main.py",)),
    ("reasoning_brain", "LLM Reasoning & Tool Orchestration Engine", ("core/brain.py",)),
    ("intent_routing", "Local Deterministic Intent Router", ("core/intents.py", "core/phrases.py")),
    ("capability_system", "Dynamic Capability Registry & Catalog", ("core/capabilities.py", "tools/capability_catalog.py")),
    ("codebase_intelligence", "Static AST Codebase Index & Architecture Knowledge", ("core/codebase.py", "core/architecture.py")),
    ("memory_persistence", "SQLite Memory & Persistent Task Plans", ("core/memory.py", "core/task_runs.py", "tools/personal_memory.py", "tools/task_management.py")),
    ("safety_gate", "Safety Classifier & Confirmation Gate", ("core/safety.py",)),
    ("self_development", "Isolated Git Worktree Self-Development & Coding Providers", ("core/selfdev.py", "core/coding_providers.py", "core/orchestrator.py", "core/improvement.py", "core/dev_changelog.py", "tools/self_engineer.py", "tools/dependency_manager.py")),
    ("updater", "Cryptographically Signed GitHub Self-Updater", ("core/updater.py", "core/version.py", "tools/updater_tools.py")),
    ("voice_pipeline", "Zero-GPU CPU Wake-Word, Whisper STT & TTS Pipeline", ("voice/listener.py", "voice/speaker.py")),
    ("desktop_and_os", "Desktop Automation, Screen Vision & OS Tools", ("tools/app_control.py", "tools/system_ops.py", "tools/file_ops.py", "tools/code_runner.py")),
    ("web_research", "Autonomous Research, Technical Learning & Webpage Extraction", ("core/research.py", "tools/web_research.py", "tools/tech_learning.py")),
    ("ui_bridge", "PySide6 Bridge & Frozen QML Hologram HUD", ("ui/app.py", "ui/bridge.py")),
    ("paths_config", "OS App-Data Path & Settings Resolution", ("core/paths.py", "core/progress.py")),
)


def _format_arg(arg: ast.arg, default_node: ast.expr | None = None, prefix: str = "") -> str:
    piece = prefix + arg.arg
    if arg.annotation is not None:
        try:
            piece += f": {ast.unparse(arg.annotation)}"
        except Exception:
            pass
    if default_node is not None:
        try:
            piece += f" = {ast.unparse(default_node)}"
        except Exception:
            piece += " = ..."
    return piece


def _format_signature(node: ast.FunctionDef | ast.AsyncFunctionDef) -> tuple[str, list[dict[str, str]], str]:
    """Return formatted signature string, structured parameter list, and return type."""
    args = node.args
    pos_args = list(args.posonlyargs) + list(args.args)
    num_pos = len(pos_args)
    defaults = [None] * (num_pos - len(args.defaults)) + list(args.defaults)
    rendered: list[str] = []
    structured_params: list[dict[str, str]] = []

    for idx, arg in enumerate(pos_args):
        default_node = defaults[idx]
        rendered.append(_format_arg(arg, default_node))
        if idx == len(args.posonlyargs) - 1 and args.posonlyargs:
            rendered.append("/")
        if arg.arg not in {"self", "cls"}:
            structured_params.append(
                {
                    "name": arg.arg,
                    "type": ast.unparse(arg.annotation) if arg.annotation is not None else "unknown",
                    "required": "true" if default_node is None else "false",
                }
            )

    if args.vararg is not None:
        rendered.append(_format_arg(args.vararg, prefix="*"))
        structured_params.append(
            {
                "name": f"*{args.vararg.arg}",
                "type": ast.unparse(args.vararg.annotation) if args.vararg.annotation is not None else "unknown",
                "required": "false",
            }
        )
    elif args.kwonlyargs:
        rendered.append("*")

    for kw_arg, kw_default in zip(args.kwonlyargs, args.kw_defaults):
        rendered.append(_format_arg(kw_arg, kw_default))
        structured_params.append(
            {
                "name": kw_arg.arg,
                "type": ast.unparse(kw_arg.annotation) if kw_arg.annotation is not None else "unknown",
                "required": "true" if kw_default is None else "false",
            }
        )

    if args.kwarg is not None:
        rendered.append(_format_arg(args.kwarg, prefix="**"))
        structured_params.append(
            {
                "name": f"**{args.kwarg.arg}",
                "type": ast.unparse(args.kwarg.annotation) if args.kwarg.annotation is not None else "unknown",
                "required": "false",
            }
        )

    ret_type = ast.unparse(node.returns) if node.returns is not None else "unknown"
    ret_suffix = f" -> {ret_type}" if node.returns is not None else ""
    prefix = "async def " if isinstance(node, ast.AsyncFunctionDef) else "def "
    sig = f"{prefix}{node.name}({', '.join(rendered)}){ret_suffix}"
    return sig, structured_params, ret_type


def _is_inside_optional_try(node: ast.AST, parents: dict[int, ast.AST]) -> bool:
    """Return True if an import sits inside a try/except ImportError/Exception guard."""
    cur: ast.AST | None = node
    while cur is not None:
        parent = parents.get(id(cur))
        if isinstance(parent, ast.Try) and cur in parent.body:
            for handler in parent.handlers:
                if handler.type is None:
                    return True
                txt = ast.unparse(handler.type)
                if any(tok in txt for tok in ("ImportError", "ModuleNotFoundError", "Exception")):
                    return True
        if isinstance(parent, ast.If):
            test_txt = ast.unparse(parent.test)
            if "TYPE_CHECKING" in test_txt:
                return True
        cur = parent
    return False


def _resolve_relative_module(current_module: str, is_package: bool, level: int, target: str) -> str:
    if level <= 0:
        return target
    parts = current_module.split(".")
    base = parts if is_package else parts[:-1]
    trim = max(0, level - 1)
    anchor = base[: len(base) - trim] if trim <= len(base) else []
    if target:
        return ".".join([*anchor, target])
    return ".".join(anchor)


@dataclass
class SymbolInfo:
    """Extracted metadata for a Python function, method, or class."""

    name: str
    qualified_name: str
    kind: str  # "function" | "async_function" | "class" | "method"
    signature: str
    summary: str
    docstring: str
    start_line: int
    end_line: int
    params: list[dict[str, str]] = field(default_factory=list)
    return_type: str = "unknown"


@dataclass
class ModuleInfo:
    """Static AST analysis of a single repository Python module."""

    path: str
    module_name: str
    is_package: bool
    summary: str
    docstring: str
    line_count: int
    mtime_ns: int
    size: int
    symbols: list[SymbolInfo] = field(default_factory=list)
    project_imports: list[str] = field(default_factory=list)
    third_party_imports: list[str] = field(default_factory=list)
    stdlib_imports: list[str] = field(default_factory=list)
    optional_imports: list[str] = field(default_factory=list)
    unresolved_internal_imports: list[str] = field(default_factory=list)
    missing_third_party: list[str] = field(default_factory=list)
    optional_missing_third_party: list[str] = field(default_factory=list)
    parse_error: str = ""


class CodebaseIndex:
    """Incrementally maintained AST codebase index, dependency graph, and locator."""

    def __init__(self, root: Path | None = None) -> None:
        resolved = root or get_source_repo_dir() or get_bundle_dir()
        self.root = resolved.resolve()
        self._lock = threading.RLock()
        self.modules: dict[str, ModuleInfo] = {}
        self.reverse_deps: dict[str, list[str]] = {}
        self.project_files: list[str] = []
        self._file_stamps: dict[str, tuple[int, int]] = {}

    @property
    def fingerprint(self) -> str:
        """Compact hash-like fingerprint summarizing current source timestamps."""
        if not self._file_stamps:
            return "empty"
        newest = max((stamp[0] for stamp in self._file_stamps.values()), default=0)
        return f"{len(self._file_stamps)}:{newest}"

    def _enumerate_project_files(self) -> tuple[list[str], dict[str, tuple[int, int]]]:
        files: list[str] = []
        stamps: dict[str, tuple[int, int]] = {}
        allowed_suffixes = {".py", ".qml", ".frag", ".json", ".ps1", ".spec", ".txt", ".iss", ".md"}

        for folder in _SCAN_DIRS:
            base = self.root / folder
            if not base.is_dir():
                continue
            for p in sorted(base.rglob("*")):
                if not p.is_file() or any(part in _IGNORED_PARTS for part in p.parts):
                    continue
                if p.suffix.lower() not in allowed_suffixes:
                    continue
                rel = p.relative_to(self.root).as_posix()
                files.append(rel)
                if p.suffix.lower() == ".py" and p.parts[len(self.root.parts)] in _PYTHON_SCAN_DIRS:
                    try:
                        st = p.stat()
                        stamps[rel] = (st.st_mtime_ns, st.st_size)
                    except OSError:
                        pass

        for root_name in _ROOT_FILES:
            p = self.root / root_name
            if p.is_file():
                files.append(root_name)
                if p.suffix.lower() == ".py":
                    try:
                        st = p.stat()
                        stamps[root_name] = (st.st_mtime_ns, st.st_size)
                    except OSError:
                        pass

        files.sort()
        return files, stamps

    @staticmethod
    def _path_to_module(rel_path: str) -> tuple[str, bool]:
        if rel_path == "main.py":
            return "main", False
        pure = rel_path[:-3].replace("/", ".")
        if pure.endswith(".__init__"):
            return pure[: -len(".__init__")], True
        return pure, False

    def _internal_module_exists(self, mod_name: str, known_modules: set[str]) -> bool:
        if not mod_name:
            return False
        if mod_name in known_modules:
            return True
        parts = mod_name.split(".")
        rel_file = self.root.joinpath(*parts).with_suffix(".py")
        rel_pkg = self.root.joinpath(*parts) / "__init__.py"
        return rel_file.is_file() or rel_pkg.is_file()

    def _parse_module(self, rel_path: str, stamp: tuple[int, int]) -> ModuleInfo:
        full_path = self.root / rel_path
        mod_name, is_pkg = self._path_to_module(rel_path)
        try:
            text = full_path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            return ModuleInfo(
                path=rel_path,
                module_name=mod_name,
                is_package=is_pkg,
                summary="",
                docstring="",
                line_count=0,
                mtime_ns=stamp[0],
                size=stamp[1],
                parse_error=f"Read error: {exc}",
            )

        line_count = len(text.splitlines())
        try:
            tree = ast.parse(text, filename=str(full_path))
        except SyntaxError as exc:
            return ModuleInfo(
                path=rel_path,
                module_name=mod_name,
                is_package=is_pkg,
                summary="",
                docstring="",
                line_count=line_count,
                mtime_ns=stamp[0],
                size=stamp[1],
                parse_error=f"SyntaxError line {exc.lineno}: {exc.msg}",
            )

        parents: dict[int, ast.AST] = {}
        for parent_node in ast.walk(tree):
            for child in ast.iter_child_nodes(parent_node):
                parents[id(child)] = parent_node

        mod_doc = (ast.get_docstring(tree) or "").strip()
        mod_summary = mod_doc.splitlines()[0].strip() if mod_doc else ""

        symbols: list[SymbolInfo] = []
        for stmt in tree.body:
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                sig, params, ret_t = _format_signature(stmt)
                doc = (ast.get_docstring(stmt) or "").strip()
                symbols.append(
                    SymbolInfo(
                        name=stmt.name,
                        qualified_name=f"{mod_name}.{stmt.name}",
                        kind="async_function" if isinstance(stmt, ast.AsyncFunctionDef) else "function",
                        signature=sig,
                        summary=doc.splitlines()[0].strip() if doc else "",
                        docstring=doc,
                        start_line=stmt.lineno,
                        end_line=getattr(stmt, "end_lineno", stmt.lineno) or stmt.lineno,
                        params=params,
                        return_type=ret_t,
                    )
                )
            elif isinstance(stmt, ast.ClassDef):
                doc = (ast.get_docstring(stmt) or "").strip()
                bases = [ast.unparse(b) for b in stmt.bases]
                base_str = f"({', '.join(bases)})" if bases else ""
                symbols.append(
                    SymbolInfo(
                        name=stmt.name,
                        qualified_name=f"{mod_name}.{stmt.name}",
                        kind="class",
                        signature=f"class {stmt.name}{base_str}",
                        summary=doc.splitlines()[0].strip() if doc else "",
                        docstring=doc,
                        start_line=stmt.lineno,
                        end_line=getattr(stmt, "end_lineno", stmt.lineno) or stmt.lineno,
                    )
                )
                for member in stmt.body:
                    if isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        msig, mparams, mret = _format_signature(member)
                        mdoc = (ast.get_docstring(member) or "").strip()
                        symbols.append(
                            SymbolInfo(
                                name=f"{stmt.name}.{member.name}",
                                qualified_name=f"{mod_name}.{stmt.name}.{member.name}",
                                kind="method",
                                signature=msig,
                                summary=mdoc.splitlines()[0].strip() if mdoc else "",
                                docstring=mdoc,
                                start_line=member.lineno,
                                end_line=getattr(member, "end_lineno", member.lineno) or member.lineno,
                                params=mparams,
                                return_type=mret,
                            )
                        )

        proj_imports: set[str] = set()
        third_imports: set[str] = set()
        stdlib_imports: set[str] = set()
        optional_imports: set[str] = set()

        for node in ast.walk(tree):
            is_opt = _is_inside_optional_try(node, parents)
            if isinstance(node, ast.Import):
                for alias in node.names:
                    full = alias.name
                    root_pkg = full.split(".", 1)[0]
                    if root_pkg in _PYTHON_SCAN_DIRS or full == "main":
                        proj_imports.add(full)
                    elif root_pkg in _STDLIB_MODULES or root_pkg == "__future__":
                        stdlib_imports.add(root_pkg)
                    else:
                        third_imports.add(root_pkg)
                        if is_opt:
                            optional_imports.add(root_pkg)
            elif isinstance(node, ast.ImportFrom):
                raw_mod = node.module or ""
                resolved_mod = _resolve_relative_module(mod_name, is_pkg, node.level, raw_mod)
                if not resolved_mod:
                    continue
                root_pkg = resolved_mod.split(".", 1)[0]
                if root_pkg in _PYTHON_SCAN_DIRS or resolved_mod == "main":
                    # Capture exact target submodules if aliases refer to submodules under package
                    if len(resolved_mod.split(".")) == 1 and node.names:
                        for alias in node.names:
                            if alias.name != "*":
                                candidate = f"{resolved_mod}.{alias.name}"
                                if self.root.joinpath(*candidate.split(".")).with_suffix(".py").is_file():
                                    proj_imports.add(candidate)
                                    continue
                            proj_imports.add(resolved_mod)
                    else:
                        proj_imports.add(resolved_mod)
                elif root_pkg in _STDLIB_MODULES or root_pkg == "__future__":
                    stdlib_imports.add(root_pkg)
                else:
                    third_imports.add(root_pkg)
                    if is_opt:
                        optional_imports.add(root_pkg)

        return ModuleInfo(
            path=rel_path,
            module_name=mod_name,
            is_package=is_pkg,
            summary=mod_summary,
            docstring=mod_doc,
            line_count=line_count,
            mtime_ns=stamp[0],
            size=stamp[1],
            symbols=symbols,
            project_imports=sorted(proj_imports),
            third_party_imports=sorted(third_imports),
            stdlib_imports=sorted(stdlib_imports),
            optional_imports=sorted(optional_imports),
        )

    def refresh(self, force: bool = False) -> bool:
        """Incrementally parse any added, changed, or deleted source files.

        Returns True when one or more files changed since the previous refresh.
        """
        with self._lock:
            files, new_stamps = self._enumerate_project_files()
            self.project_files = files

            if force:
                changed_paths = set(new_stamps)
                removed_paths = set(self.modules)
            else:
                changed_paths = {
                    p for p, stamp in new_stamps.items() if self._file_stamps.get(p) != stamp
                }
                removed_paths = set(self.modules) - set(new_stamps)

            if not changed_paths and not removed_paths and self.modules:
                return False

            for rem in removed_paths:
                self.modules.pop(rem, None)
                self._file_stamps.pop(rem, None)

            for chg in sorted(changed_paths):
                stamp = new_stamps[chg]
                self.modules[chg] = self._parse_module(chg, stamp)
                self._file_stamps[chg] = stamp

            self._rebuild_dependency_links()
            return True

    def _rebuild_dependency_links(self) -> None:
        known_modules = {info.module_name: info.path for info in self.modules.values()}
        known_set = set(known_modules)
        rev: dict[str, set[str]] = {info.path: set() for info in self.modules.values()}

        for info in self.modules.values():
            unresolved_internal: list[str] = []
            for imp in info.project_imports:
                target_path = known_modules.get(imp)
                if target_path is not None and target_path != info.path:
                    rev.setdefault(target_path, set()).add(info.path)
                elif target_path is None and not self._internal_module_exists(imp, known_set):
                    unresolved_internal.append(imp)

            missing_req: list[str] = []
            missing_opt: list[str] = []
            opt_set = set(info.optional_imports)
            for pkg in info.third_party_imports:
                # Tests may install/test optional packages dynamically; avoid false positives on non-importable stubs
                try:
                    spec = importlib.util.find_spec(pkg)
                except (ValueError, ImportError):
                    spec = None
                if spec is None:
                    if pkg in opt_set:
                        missing_opt.append(pkg)
                    else:
                        missing_req.append(pkg)

            info.unresolved_internal_imports = unresolved_internal
            info.missing_third_party = missing_req
            info.optional_missing_third_party = missing_opt

        self.reverse_deps = {k: sorted(v) for k, v in rev.items()}

    def get_module(self, module_or_path: str) -> ModuleInfo | None:
        self.refresh()
        key = module_or_path.strip().replace("\\", "/").lstrip("/")
        with self._lock:
            if key in self.modules:
                return self.modules[key]
            mod_norm = key[:-3] if key.endswith(".py") else key
            mod_norm = mod_norm.replace("/", ".")
            for info in self.modules.values():
                if info.module_name == mod_norm or info.path.endswith(f"/{key}") or info.path == key:
                    return info
        return None

    def get_overview(self, capability_count: int | None = None, load_errors: dict[str, str] | None = None) -> dict[str, Any]:
        """Return a structured, concise architectural overview suitable for LLM inspection."""
        self.refresh()
        with self._lock:
            subsystems: list[dict[str, Any]] = []
            assigned_paths: set[str] = set()
            for sub_id, title, paths in _SUBSYSTEM_RULES:
                entries: list[dict[str, Any]] = []
                for p in paths:
                    info = self.modules.get(p)
                    if info is not None:
                        assigned_paths.add(p)
                        top_syms = [s.name for s in info.symbols if s.kind != "method" and not s.name.startswith("_")][:24]
                        entries.append(
                            {
                                "path": info.path,
                                "module": info.module_name,
                                "lines": info.line_count,
                                "summary": info.summary,
                                "key_symbols": top_syms,
                                "depends_on": info.project_imports[:10],
                                "used_by": self.reverse_deps.get(info.path, [])[:10],
                            }
                        )
                if entries:
                    subsystems.append({"subsystem": sub_id, "title": title, "modules": entries})

            other_tools = [
                {
                    "path": info.path,
                    "module": info.module_name,
                    "summary": info.summary,
                    "functions": [s.name for s in info.symbols if s.kind == "function" and not s.name.startswith("_")],
                }
                for path, info in sorted(self.modules.items())
                if path.startswith("tools/") and path not in assigned_paths and not Path(path).name.startswith("_")
            ]

            health = self.audit_health(load_errors=load_errors)
            return {
                "repo_root": str(self.root),
                "fingerprint": self.fingerprint,
                "total_project_files": len(self.project_files),
                "total_python_modules": len(self.modules),
                "capability_count": capability_count,
                "subsystems": subsystems,
                "additional_tool_modules": other_tools,
                "ui_assets": [f for f in self.project_files if f.startswith(("ui/", "themes/")) and not f.endswith(".py")],
                "packaging_and_scripts": [
                    f for f in self.project_files if f.startswith("scripts/") or f in {"ultron.spec", "installer.iss", "requirements.txt", "README.md", "GEMINI.md"}
                ],
                "health": health,
            }

    def inspect_module(self, module_or_path: str) -> dict[str, Any]:
        """Return rich AST structure, exact signatures, docstrings, and dependency edges for one module."""
        info = self.get_module(module_or_path)
        if info is None:
            return {"error": f"Module '{module_or_path}' was not found in the Ultron codebase index."}
        with self._lock:
            return {
                "path": info.path,
                "module": info.module_name,
                "line_count": info.line_count,
                "summary": info.summary,
                "docstring": info.docstring,
                "parse_error": info.parse_error or None,
                "symbols": [
                    {
                        "name": s.name,
                        "kind": s.kind,
                        "signature": s.signature,
                        "summary": s.summary,
                        "lines": f"{s.start_line}-{s.end_line}",
                        "params": s.params,
                        "return_type": s.return_type,
                    }
                    for s in info.symbols
                ],
                "project_imports": info.project_imports,
                "imported_by": self.reverse_deps.get(info.path, []),
                "third_party_imports": info.third_party_imports,
                "unresolved_internal_imports": info.unresolved_internal_imports,
                "missing_third_party": info.missing_third_party,
                "optional_missing_third_party": info.optional_missing_third_party,
            }

    def locate_implementation(self, query: str, limit: int = 10) -> list[dict[str, Any]]:
        """Rank modules and symbols matching a natural-language feature or symbol query."""
        self.refresh()
        raw = query.strip()
        if not raw:
            return []
        tokens = [
            t for t in re.findall(r"[a-z0-9_]+", raw.lower())
            if len(t) >= 2 and t not in {"the", "how", "does", "what", "where", "which", "work", "works", "and", "for", "with", "are", "all", "can", "use", "your", "ultron"}
        ]
        if not tokens:
            tokens = [raw.lower()]

        scored: list[tuple[int, dict[str, Any]]] = []
        phrase = " ".join(tokens)
        with self._lock:
            for info in self.modules.values():
                if info.path.startswith("tests/"):
                    continue
                score = 0
                matched_tokens: set[str] = set()
                matched_symbols: list[dict[str, Any]] = []
                hay_path = f"{info.path} {info.module_name} {info.docstring}".lower()
                is_empty_init = info.path.endswith("__init__.py") and not info.symbols
                if phrase and phrase in hay_path:
                    score += 12
                for tok in tokens:
                    hit = False
                    if tok in info.path.lower():
                        score += 2 if is_empty_init else 8
                        hit = True
                    if tok in info.summary.lower():
                        score += 6
                        hit = True
                    elif tok in hay_path:
                        score += 2 if is_empty_init else 3
                        hit = True
                    if hit:
                        matched_tokens.add(tok)

                for sym in info.symbols:
                    sym_score = 0
                    sym_hay = f"{sym.name} {sym.signature} {sym.docstring}".lower()
                    for tok in tokens:
                        if tok == sym.name.lower():
                            sym_score += 12
                            matched_tokens.add(tok)
                        elif tok in sym.name.lower():
                            sym_score += 6
                            matched_tokens.add(tok)
                        if tok in sym.signature.lower():
                            sym_score += 3
                            matched_tokens.add(tok)
                        if tok in sym.docstring.lower():
                            sym_score += 2
                            matched_tokens.add(tok)
                        elif tok in sym_hay:
                            matched_tokens.add(tok)
                    if sym_score > 0:
                        score += sym_score
                        matched_symbols.append(
                            {
                                "name": sym.name,
                                "signature": sym.signature,
                                "line": sym.start_line,
                                "summary": sym.summary,
                            }
                        )

                if score > 0:
                    score += len(matched_tokens) * 10
                    scored.append(
                        (
                            score,
                            {
                                "path": info.path,
                                "module": info.module_name,
                                "score": score,
                                "summary": info.summary,
                                "matched_symbols": matched_symbols[:8],
                                "project_imports": info.project_imports[:8],
                                "imported_by": self.reverse_deps.get(info.path, [])[:8],
                            },
                        )
                    )

        scored.sort(key=lambda item: (-item[0], item[1]["path"]))
        return [entry for _, entry in scored[: max(1, min(25, int(limit)))]]

    def search_code(self, query: str, limit: int = 25, include_tests: bool = True) -> list[str]:
        """Literal case-insensitive search across indexed Python and source files."""
        self.refresh()
        needle = query.strip().casefold()
        if not needle:
            return []
        results: list[str] = []
        cap = max(1, min(100, int(limit)))
        with self._lock:
            paths = list(self.project_files)
        for rel in paths:
            if not include_tests and rel.startswith("tests/"):
                continue
            if not rel.endswith((".py", ".qml", ".ps1", ".spec", ".iss", ".md")):
                continue
            target = self.root / rel
            try:
                for line_no, line in enumerate(target.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                    if needle in line.casefold():
                        results.append(f"{rel}:{line_no}: {line.strip()[:220]}")
                        if len(results) >= cap:
                            return results
            except OSError:
                continue
        return results

    def audit_health(self, load_errors: dict[str, str] | None = None) -> dict[str, Any]:
        """Report parse errors, unresolved internal imports, missing third-party imports, and load errors."""
        self.refresh()
        parse_errors: list[dict[str, str]] = []
        unresolved_internal: list[dict[str, Any]] = []
        missing_packages: list[dict[str, Any]] = []
        optional_missing: list[dict[str, Any]] = []
        unannotated_tools: list[dict[str, Any]] = []

        with self._lock:
            for info in sorted(self.modules.values(), key=lambda m: m.path):
                if info.parse_error:
                    parse_errors.append({"path": info.path, "error": info.parse_error})
                if info.unresolved_internal_imports:
                    unresolved_internal.append({"path": info.path, "imports": info.unresolved_internal_imports})
                if info.missing_third_party and not info.path.startswith("tests/"):
                    missing_packages.append({"path": info.path, "packages": info.missing_third_party})
                if info.optional_missing_third_party and not info.path.startswith("tests/"):
                    optional_missing.append({"path": info.path, "packages": info.optional_missing_third_party})
                if info.path.startswith("tools/") and not Path(info.path).name.startswith("_"):
                    for sym in info.symbols:
                        if sym.kind == "function" and not sym.name.startswith("_"):
                            if not sym.docstring or sym.return_type == "unknown":
                                unannotated_tools.append({"path": info.path, "function": sym.name})

        return {
            "parse_errors": parse_errors,
            "unresolved_internal_imports": unresolved_internal,
            "missing_required_packages": missing_packages,
            "missing_optional_packages": optional_missing,
            "runtime_tool_load_errors": dict(load_errors or {}),
            "tool_schema_warnings": unannotated_tools,
            "healthy": not (parse_errors or unresolved_internal or missing_packages or (load_errors or {})),
        }


_INDEX_LOCK = threading.Lock()
_CACHED_INDEX: CodebaseIndex | None = None
_CACHED_ROOT: Path | None = None


def get_codebase_index(root: Path | None = None) -> CodebaseIndex:
    """Return a cached incremental CodebaseIndex refreshed against current files."""
    global _CACHED_INDEX, _CACHED_ROOT
    resolved = (root or get_source_repo_dir() or get_bundle_dir()).resolve()
    with _INDEX_LOCK:
        if _CACHED_INDEX is None or _CACHED_ROOT != resolved:
            _CACHED_INDEX = CodebaseIndex(resolved)
            _CACHED_ROOT = resolved
        _CACHED_INDEX.refresh()
        return _CACHED_INDEX
