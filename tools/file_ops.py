"""File search, reading, writing, organization, and deletion tools."""

from __future__ import annotations

import shutil
from pathlib import Path

from core.paths import get_source_repo_dir
from core.safety import RiskLevel, get_safety_gate


def _blocked_live_repo_path(target: Path) -> str | None:
    repo = get_source_repo_dir()
    if repo is None:
        return None
    try:
        rel = target.resolve().relative_to(repo.resolve()).as_posix()
    except ValueError:
        return None
    parts = Path(rel).parts
    protected_roots = {"core", "tools", "voice", "tests", "ui", "themes", "scripts", ".git"}
    protected_files = {"main.py", "ultron.spec", "requirements.txt", "installer.iss", "gemini.md"}
    if (parts and parts[0].lower() in protected_roots) or rel.lower() in protected_files:
        return (
            f"Error: Direct file_ops mutations to Ultron source path '{rel}' are blocked to preserve "
            "isolated Git worktree safety. Use engineer_capability() or self_modify_feature() instead."
        )
    return None


def _resolve_path(raw_path: str) -> Path:
    raw = raw_path.strip()
    norm = raw.replace("\\", "/")
    lower = norm.lower()
    for folder_name in ("Desktop", "Downloads", "Documents"):
        prefix = folder_name.lower()
        if lower == prefix or lower.startswith(f"{prefix}/"):
            rel_rest = norm[len(folder_name) :].lstrip("/")
            candidate_cwd = Path(raw).resolve()
            if not candidate_cwd.exists():
                home_dir = Path.home() / folder_name
                if home_dir.is_dir():
                    return (home_dir / rel_rest).resolve() if rel_rest else home_dir.resolve()
    return Path(raw).expanduser().resolve()


def search_files(
    directory: str,
    name_pattern: str = "*",
    extension: str | None = None,
    max_results: int = 30,
) -> list[str]:
    """Recursively search for files matching a name pattern and optional extension.

    Args:
        directory: Root directory path to search inside.
        name_pattern: Glob pattern or filename substring (default '*').
        extension: Optional file extension filter (e.g. '.py' or 'pdf').
        max_results: Maximum number of matching file paths to return.

    Returns:
        List of matching file paths as strings.
    """
    root = _resolve_path(directory)
    if not root.is_dir():
        return [f"Directory not found: {root}"]

    ext = None
    if extension:
        ext = extension.strip().lower()
        if not ext.startswith("."):
            ext = f".{ext}"

    pattern = name_pattern.strip() or "*"
    if "*" not in pattern and "?" not in pattern:
        pattern = f"*{pattern}*"

    matches: list[str] = []
    cap = max(1, min(200, int(max_results)))
    for path in root.rglob(pattern):
        if not path.is_file():
            continue
        if ext and path.suffix.lower() != ext:
            continue
        matches.append(str(path))
        if len(matches) >= cap:
            break
    return matches


def read_text_file(file_path: str, max_chars: int = 12000) -> str:
    """Read UTF-8 text contents from a file (truncated cleanly if very large).

    Args:
        file_path: Path to the text file to read.
        max_chars: Maximum number of characters to return (default 12000).

    Returns:
        File contents as a string, or an error notice.
    """
    target = _resolve_path(file_path)
    if not target.is_file():
        return f"File not found: {target}"
    try:
        text = target.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return f"Could not read {target}: {exc}"

    cap = max(200, int(max_chars))
    if len(text) > cap:
        return text[:cap] + f"\n\n... [truncated {len(text) - cap} chars]"
    return text


def write_text_file(file_path: str, content: str, overwrite: bool = False) -> str:
    """Write text content to a file, requiring confirmation before overwriting an existing file.

    Args:
        file_path: Destination file path.
        content: Text content to write.
        overwrite: Set True to allow overwriting if the file already exists (still gated by safety).

    Returns:
        Confirmation message or cancellation/error notice.
    """
    target = _resolve_path(file_path)
    blocked = _blocked_live_repo_path(target)
    if blocked:
        return blocked
    if target.exists():
        if not overwrite:
            return (
                f"File already exists at {target}. Pass overwrite=True if you intend to replace it."
            )
        gate = get_safety_gate()
        if not gate.confirm(
            "write_text_file_overwrite",
            f"Overwrite existing file '{target.name}'?",
            details=f"Path: {target}\nNew size: {len(content)} chars",
            risk_hint=RiskLevel.CONFIRM_REQUIRED,
        ):
            return f"Cancelled overwrite of {target}: user denied confirmation."

    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    return f"Wrote {len(content)} characters to {target}."


def create_folder(folder_path: str) -> str:
    """Create a directory (and any missing parent directories).

    Args:
        folder_path: Path of the folder to create.

    Returns:
        Confirmation message with the created directory path.
    """
    target = _resolve_path(folder_path)
    target.mkdir(parents=True, exist_ok=True)
    return f"Folder ready at {target}."


def move_or_rename_file(
    source_path: str, destination_path: str, overwrite: bool = False
) -> str:
    """Move or rename a file or folder. Overwriting an existing destination requires confirmation.

    Args:
        source_path: Existing file or directory path.
        destination_path: Target path (file or destination directory).
        overwrite: Allow replacing an existing destination file (gated by safety).

    Returns:
        Confirmation message or cancellation/error notice.
    """
    src = _resolve_path(source_path)
    dst = _resolve_path(destination_path)
    if not src.exists():
        return f"Source path does not exist: {src}"

    final_dst = dst / src.name if dst.is_dir() else dst
    blocked = _blocked_live_repo_path(src) or _blocked_live_repo_path(final_dst)
    if blocked:
        return blocked
    if final_dst.exists():
        if not overwrite:
            return f"Destination already exists at {final_dst}. Set overwrite=True to replace."
        gate = get_safety_gate()
        if not gate.confirm(
            "move_or_rename_file_overwrite",
            f"Overwrite existing destination '{final_dst.name}'?",
            details=f"Source: {src}\nDestination: {final_dst}",
            risk_hint=RiskLevel.CONFIRM_REQUIRED,
        ):
            return f"Cancelled move/overwrite to {final_dst}: user denied confirmation."

    final_dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(src), str(final_dst))
    return f"Moved {src} -> {final_dst}."


def delete_file_or_folder(target_path: str) -> str:
    """Permanently delete a file or directory tree (strictly requires confirmation).

    Args:
        target_path: Path of the file or folder to delete.

    Returns:
        Deletion confirmation or cancellation/error notice.
    """
    target = _resolve_path(target_path)
    blocked = _blocked_live_repo_path(target)
    if blocked:
        return blocked
    if not target.exists():
        return f"Target does not exist: {target}"

    kind = "folder (recursive)" if target.is_dir() else "file"
    gate = get_safety_gate()
    if not gate.confirm(
        "delete_file_or_folder",
        f"Permanently delete {kind} '{target.name}'?",
        details=str(target),
        risk_hint=RiskLevel.CONFIRM_REQUIRED,
    ):
        return f"Deletion cancelled for {target}: user denied confirmation."

    if target.is_dir():
        shutil.rmtree(target)
    else:
        target.unlink()
    return f"Deleted {kind}: {target}."
