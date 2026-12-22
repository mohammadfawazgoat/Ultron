"""Per-turn tool execution ledger for safe orchestration resumption across model fallbacks."""

from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# Mutating / side-effecting tools protected by target-level idempotency across fallback passes.
_MUTATING_TARGET_PARAM: dict[str, tuple[str, ...]] = {
    "write_text_file": ("file_path",),
    "create_folder": ("folder_path",),
    "move_or_rename_file": ("source_path", "destination_path"),
    "delete_file_or_folder": ("target_path",),
    "save_learned_knowledge": ("topic",),
    "save_implementation_spec": ("feature_name",),
    "record_architecture_knowledge": ("title",),
    "install_approved_dependency": ("package", "version"),
    "promote_self_change": ("change_id",),
    "rollback_self_change": ("change_id",),
    "discard_self_change": ("change_id",),
    "record_task_completion": ("run_id",),
    "run_python_script": ("code",),
    "run_shell_command": ("command",),
    "remember_personal_fact": ("name",),
    "forget_personal_fact": ("name",),
    "create_task_plan": ("goal",),
    "launch_app_or_url": ("target",),
    "close_app_or_process": ("name_or_pid",),
    "set_windows_setting": ("setting",),
    "set_display_resolution": ("width", "height"),
}


def canonical_args_key(name: str, args: dict[str, Any]) -> str:
    """Return deterministic key string for (tool_name, args)."""
    try:
        encoded = json.dumps(args, sort_keys=True, default=str, ensure_ascii=True)
    except TypeError:
        encoded = repr(args)
    return f"{name}:{encoded}"


def mutation_target_key(name: str, args: dict[str, Any]) -> str | None:
    """Return canonical target key for mutating tools, or None for non-mutating reads."""
    params = _MUTATING_TARGET_PARAM.get(name)
    if not params:
        return None
    parts: list[str] = []
    for p in params:
        raw = str(args.get(p, "")).strip()
        if p in {"file_path", "folder_path", "source_path", "destination_path", "target_path"} and raw:
            try:
                raw = str(Path(raw).expanduser().resolve()).lower()
            except OSError:
                raw = raw.lower()
        else:
            raw = raw.lower()
        parts.append(f"{p}={raw}")
    return f"{name}@{'|'.join(parts)}"


@dataclass
class LedgerEntry:
    """One recorded tool invocation inside a single UltronBrain.ask() turn."""

    call_id: int
    pass_index: int
    step: int
    tool: str
    module: str
    args: dict[str, Any]
    call_key: str
    target_key: str | None
    status: str = "in_flight"  # in_flight | success | error | denied | blocked | unavailable | uncertain
    output: Any = None
    error: str = ""
    duration_ms: int = 0
    started_at: float = field(default_factory=time.perf_counter)
    context: dict[str, Any] = field(default_factory=dict)

    def to_envelope(self) -> dict[str, Any]:
        return {
            "tool": self.tool,
            "args": self.args,
            "status": self.status,
            "output": self.output,
            "error": self.error,
            "duration_ms": self.duration_ms,
            "context": dict(self.context),
        }


class TurnExecutionLedger:
    """Tracks every tool call within one user turn across provider retries and model fallbacks.

    Strictly turn-scoped (created fresh per `UltronBrain.ask` invocation) so execution
    history never leaks across separate user turns or conversations.
    """

    def __init__(self, max_steps: int = 24) -> None:
        self.max_steps = max(1, int(max_steps))
        self.pass_index: int = 1
        self.steps_used: int = 0
        self.entries: list[LedgerEntry] = []
        self._lock = threading.Lock()
        self._prior_pass_end: int = 0
        self._total_failures_by_call: dict[str, int] = {}
        self._pass_failures_by_call: dict[str, int] = {}

    @property
    def has_prior_activity(self) -> bool:
        """Return True if an earlier provider pass in this turn recorded tool calls."""
        with self._lock:
            return bool(self.entries)

    def begin_fallback_pass(self) -> None:
        """Transition ledger to a resumed pass after a transient provider failure."""
        with self._lock:
            for entry in self.entries:
                if entry.status == "in_flight":
                    entry.status = "uncertain"
                    entry.error = "Invocation interrupted before completion; state uncertain."
                    entry.context["interrupted"] = True
            self.pass_index += 1
            self._prior_pass_end = len(self.entries)
            self._pass_failures_by_call.clear()

    def remaining_rounds(self) -> int:
        """Return remaining orchestration loop rounds within this turn's step ceiling."""
        with self._lock:
            return max(0, self.max_steps - self.steps_used)

    def consume_round(self) -> int:
        """Increment cumulative turn steps and return the 1-based step index."""
        with self._lock:
            self.steps_used += 1
            return self.steps_used

    def preflight_lookup(
        self, name: str, args: dict[str, Any]
    ) -> tuple[str, LedgerEntry | None]:
        """Inspect prior ledger entries before executing `name(**args)`.

        Returns:
            ('execute', None) to proceed normally,
            ('reuse', prior_entry) when a completed call's result should be reused without re-executing,
            ('block_uncertain', prior_entry) when a previous invocation was interrupted/uncertain,
            ('block_duplicate_failure', prior_entry) when identical failing retries are exhausted.
        """
        call_key = canonical_args_key(name, args)
        tkey = mutation_target_key(name, args)

        with self._lock:
            # 1. Never blindly repeat an interrupted / uncertain call from earlier in the turn.
            for entry in reversed(self.entries):
                if entry.status == "uncertain" and (
                    entry.call_key == call_key or (tkey and entry.target_key == tkey)
                ):
                    return "block_uncertain", entry

            # 2. On resumed fallback passes, reuse completed prior-pass tool calls instead of repeating them.
            prior_entries = self.entries[: self._prior_pass_end]
            for entry in reversed(prior_entries):
                if entry.status == "success":
                    if entry.call_key == call_key:
                        return "reuse", entry
                    if tkey is not None and entry.target_key == tkey:
                        return "reuse", entry

            # 3. Prevent blind identical failure loops within the same pass or >=2 total across passes.
            if self._pass_failures_by_call.get(call_key, 0) >= 1:
                fail_entry = next(
                    (e for e in reversed(self.entries) if e.call_key == call_key and e.status in {"error", "unavailable"}),
                    None,
                )
                return "block_duplicate_failure", fail_entry
            if self._total_failures_by_call.get(call_key, 0) >= 2:
                fail_entry = next(
                    (e for e in reversed(self.entries) if e.call_key == call_key and e.status in {"error", "unavailable"}),
                    None,
                )
                return "block_duplicate_failure", fail_entry

        return "execute", None

    def begin_call(
        self,
        *,
        step: int,
        tool: str,
        module: str,
        args: dict[str, Any],
    ) -> LedgerEntry:
        """Record an in-flight tool invocation before calling it."""
        with self._lock:
            entry = LedgerEntry(
                call_id=len(self.entries) + 1,
                pass_index=self.pass_index,
                step=step,
                tool=tool,
                module=module,
                args=args,
                call_key=canonical_args_key(tool, args),
                target_key=mutation_target_key(tool, args),
                status="in_flight",
                context={"module": module, "step": step, "pass": self.pass_index},
            )
            self.entries.append(entry)
            return entry

    def finalize_call(
        self,
        entry: LedgerEntry,
        *,
        status: str,
        output: Any,
        error: str,
        duration_ms: int,
        extra_context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Finalize an in-flight entry cleanly and return its structured envelope."""
        with self._lock:
            entry.status = status
            entry.output = output
            entry.error = error
            entry.duration_ms = duration_ms
            if extra_context:
                entry.context.update(extra_context)
            if status in {"error", "unavailable"}:
                self._pass_failures_by_call[entry.call_key] = self._pass_failures_by_call.get(entry.call_key, 0) + 1
                self._total_failures_by_call[entry.call_key] = self._total_failures_by_call.get(entry.call_key, 0) + 1
                entry.context["failure_count_for_call"] = self._total_failures_by_call[entry.call_key]
            return entry.to_envelope()

    def mark_interrupted(self, entry: LedgerEntry, reason: str = "Interrupted before tool returned.") -> dict[str, Any]:
        """Mark an unfinished call as uncertain instead of falsely labeling it failed or complete."""
        with self._lock:
            entry.status = "uncertain"
            entry.error = reason
            entry.context["interrupted"] = True
            return entry.to_envelope()

    def record_synthetic(
        self,
        *,
        step: int,
        tool: str,
        module: str,
        args: dict[str, Any],
        status: str,
        output: Any,
        error: str,
        extra_context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Append a synthetic ledger record (reused / blocked / unregistered) preserving full trace."""
        with self._lock:
            ctx = {"module": module, "step": step, "pass": self.pass_index}
            if extra_context:
                ctx.update(extra_context)
            entry = LedgerEntry(
                call_id=len(self.entries) + 1,
                pass_index=self.pass_index,
                step=step,
                tool=tool,
                module=module,
                args=args,
                call_key=canonical_args_key(tool, args),
                target_key=mutation_target_key(tool, args),
                status=status,
                output=output,
                error=error,
                duration_ms=0,
                context=ctx,
            )
            self.entries.append(entry)
            return entry.to_envelope()

    def snapshot_trace(self) -> list[dict[str, Any]]:
        """Return serialized trace of all entries recorded during this turn."""
        with self._lock:
            return [e.to_envelope() for e in self.entries]

    def export_state(self) -> dict[str, Any]:
        """Serialize full resumable ledger state for cross-interruption / restart persistence."""
        with self._lock:
            return {
                "max_steps": self.max_steps,
                "pass_index": self.pass_index,
                "steps_used": self.steps_used,
                "prior_pass_end": self._prior_pass_end,
                "total_failures_by_call": dict(self._total_failures_by_call),
                "pass_failures_by_call": dict(self._pass_failures_by_call),
                "entries": [
                    {
                        "call_id": e.call_id,
                        "pass_index": e.pass_index,
                        "step": e.step,
                        "tool": e.tool,
                        "module": e.module,
                        "args": e.args,
                        "call_key": e.call_key,
                        "target_key": e.target_key,
                        "status": e.status,
                        "output": e.output,
                        "error": e.error,
                        "duration_ms": e.duration_ms,
                        "context": dict(e.context),
                    }
                    for e in self.entries
                ],
            }

    @classmethod
    def from_state(cls, state: dict[str, Any], *, max_steps_default: int = 24) -> "TurnExecutionLedger":
        """Rehydrate a persisted ledger snapshot so interrupted tasks resume without repeating mutations."""
        max_steps = max(1, int(state.get("max_steps") or max_steps_default))
        ledger = cls(max_steps=max_steps)
        ledger.pass_index = max(1, int(state.get("pass_index") or 1))
        ledger.steps_used = max(0, int(state.get("steps_used") or 0))
        ledger._total_failures_by_call = {
            str(k): int(v) for k, v in (state.get("total_failures_by_call") or {}).items()
        }
        ledger._pass_failures_by_call = {
            str(k): int(v) for k, v in (state.get("pass_failures_by_call") or {}).items()
        }
        for raw in state.get("entries") or []:
            if not isinstance(raw, dict):
                continue
            status = str(raw.get("status") or "error")
            error = str(raw.get("error") or "")
            ctx = dict(raw.get("context") or {})
            if status == "in_flight":
                status = "uncertain"
                error = error or "Invocation interrupted before completion; state uncertain."
                ctx["interrupted"] = True
            ledger.entries.append(
                LedgerEntry(
                    call_id=int(raw.get("call_id") or (len(ledger.entries) + 1)),
                    pass_index=int(raw.get("pass_index") or 1),
                    step=int(raw.get("step") or 1),
                    tool=str(raw.get("tool") or ""),
                    module=str(raw.get("module") or "unknown"),
                    args=dict(raw.get("args") or {}),
                    call_key=str(raw.get("call_key") or ""),
                    target_key=raw.get("target_key"),
                    status=status,
                    output=raw.get("output"),
                    error=error,
                    duration_ms=int(raw.get("duration_ms") or 0),
                    context=ctx,
                )
            )
        # Treat all restored entries as prior-pass results so fallback preflight_lookup reuses completed calls.
        ledger.pass_index += 1
        ledger._prior_pass_end = len(ledger.entries)
        ledger._pass_failures_by_call.clear()
        return ledger

    def build_resume_prompt(self, original_outbound_prompt: str) -> str:
        """Format completed, failed, and uncertain ledger entries so a fallback model resumes cleanly."""
        with self._lock:
            entries = list(self.entries)
        if not entries:
            return original_outbound_prompt

        lines = [
            original_outbound_prompt,
            "",
            "[EXECUTION LEDGER — RESUMPTION AFTER TRANSIENT PROVIDER FAILURE]",
            "The following tool calls ALREADY executed during THIS user turn before the model switch.",
            "Rules for resuming safely:",
            "1. Do NOT re-execute completed (`status=success`) reads, research calls, or file writes/mutations — use their recorded output below.",
            "2. For `status=uncertain`, do NOT assume failure and do NOT blindly re-run the mutation; inspect/verify current state first.",
            "3. Only retry a `status=error` step if you adapt arguments/approach or recover with an alternative tool.",
        ]

        remaining_budget = 14000
        for e in entries:
            args_str = json.dumps(e.args, default=str)[:300]
            header = f"- Step #{e.call_id} (pass {e.pass_index}) `{e.tool}({args_str})` => status={e.status}"
            if e.status == "success":
                out_str = json.dumps(e.output, default=str) if not isinstance(e.output, str) else e.output
                cap = min(2800, max(300, remaining_budget))
                snippet = out_str[:cap] + ("...[truncated]" if len(out_str) > cap else "")
                remaining_budget = max(0, remaining_budget - len(snippet))
                lines.append(f"{header}\n  Recorded output: {snippet}")
            elif e.status == "uncertain":
                lines.append(f"{header}\n  Warning: {e.error}")
            else:
                lines.append(f"{header}\n  Error: {e.error[:500]}")

        lines.append("Continue reasoning from the last successful point and fulfill the user's request.")
        return "\n".join(lines)
