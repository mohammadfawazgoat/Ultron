"""Safety classifier and confirmation gate for Ultron tool execution."""

from __future__ import annotations

import logging
import threading
import uuid
from dataclasses import dataclass
from enum import Enum
from typing import Callable

from core.paths import ensure_user_data_dirs, get_logs_dir

logger = logging.getLogger("ultron.safety")


class RiskLevel(str, Enum):
    """Classification of tool action risk."""

    SAFE = "SAFE"
    CONFIRM_REQUIRED = "CONFIRM_REQUIRED"


HIGH_RISK_ACTIONS = {
    "delete_file_or_folder",
    "overwrite_file",
    "write_text_file_overwrite",
    "move_or_rename_file_overwrite",
    "run_python_script",
    "run_shell_command",
    "modify_system_setting",
    "modify_registry",
}

# These operations always require an explicit operator decision, even if the
# general Safe Mode setting is switched off. Self-development must never disable
# or bypass its own promotion, execution, or rollback gates.
ALWAYS_CONFIRM_ACTIONS = HIGH_RISK_ACTIONS | {
    "self_modify_code",
    "self_promote_code",
    "self_rollback_code",
    "self_discard_candidate",
    "selfdev_run_tests",
    "self_rebuild",
    "install_dependency",
    "modify_safety_controls",
    "forget_personal_memory",
}

HIGH_RISK_KEYWORDS = (
    "delete",
    "remove",
    "unlink",
    "rmdir",
    "overwrite",
    "kill",
    "terminate",
    "taskkill",
    "registry",
    "regedit",
    "shutdown",
    "restart",
    "format",
    "shell",
    "subprocess",
    "exec",
)


@dataclass
class PendingConfirmation:
    """Tracks an in-flight confirmation prompt waiting on GUI or voice input."""

    request_id: str
    action_name: str
    description: str
    details: str
    event: threading.Event
    approved: bool = False


class SafetyGate:
    """Centralized safety gate supporting CLI prompts and async GUI/voice confirmation."""

    def __init__(self, safe_mode: bool = True, mode: str = "cli") -> None:
        self.safe_mode = safe_mode
        self.mode = mode  # "cli" or "gui"
        self._lock = threading.RLock()
        self._pending: dict[str, PendingConfirmation] = {}
        self._gui_callback: Callable[[str, str, str, str], None] | None = None
        self._cli_callback: Callable[[str, str, str], bool] | None = None
        self._ensure_audit_logger()

    def _ensure_audit_logger(self) -> None:
        ensure_user_data_dirs()
        if not any(isinstance(h, logging.FileHandler) for h in logger.handlers):
            log_file = get_logs_dir() / "safety.log"
            handler = logging.FileHandler(log_file, encoding="utf-8")
            handler.setFormatter(
                logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")
            )
            logger.addHandler(handler)
            logger.setLevel(logging.INFO)

    def set_mode(self, mode: str) -> None:
        """Switch between 'cli' and 'gui' confirmation routing."""
        self.mode = mode

    def set_safe_mode(self, enabled: bool) -> None:
        """Enable or disable interactive confirmation enforcement."""
        self.safe_mode = bool(enabled)
        logger.info("safe_mode set to %s", self.safe_mode)

    def set_gui_callback(
        self, callback: Callable[[str, str, str, str], None] | None
    ) -> None:
        """Register callback(request_id, action_name, description, details) for GUI modals."""
        self._gui_callback = callback

    def set_cli_callback(
        self, callback: Callable[[str, str, str], bool] | None
    ) -> None:
        """Register custom CLI confirmation prompt callback."""
        self._cli_callback = callback

    def classify_action(
        self,
        action_name: str,
        details: str = "",
        risk_hint: RiskLevel | None = None,
    ) -> RiskLevel:
        """Classify an action as SAFE or CONFIRM_REQUIRED."""
        normalized = action_name.strip().lower()
        if normalized in ALWAYS_CONFIRM_ACTIONS:
            return RiskLevel.CONFIRM_REQUIRED
        if risk_hint == RiskLevel.SAFE:
            return RiskLevel.SAFE
        combined = f"{normalized} {details.lower()}"
        if any(kw in combined for kw in HIGH_RISK_KEYWORDS):
            return RiskLevel.CONFIRM_REQUIRED
        if risk_hint is not None:
            return risk_hint
        return RiskLevel.SAFE

    def has_pending(self) -> bool:
        """Return True if a GUI/voice confirmation request is currently awaiting input."""
        with self._lock:
            return bool(self._pending)

    def resolve_latest(self, approved: bool) -> bool:
        """Resolve the most recent pending confirmation (used by voice yes/no responses)."""
        with self._lock:
            if not self._pending:
                return False
            latest_id = list(self._pending.keys())[-1]
        return self.resolve_confirmation(latest_id, approved)

    def resolve_confirmation(self, request_id: str, approved: bool) -> bool:
        """Resolve a pending confirmation request by ID and wake the waiting tool thread."""
        with self._lock:
            pending = self._pending.get(request_id)
            if pending is None:
                return False
            pending.approved = bool(approved)
            pending.event.set()
            return True

    def confirm(
        self,
        action_name: str,
        description: str,
        details: str = "",
        risk_hint: RiskLevel | None = None,
        timeout_seconds: float = 60.0,
    ) -> bool:
        """Gate an action through risk classification and explicit user confirmation."""
        risk = self.classify_action(action_name, details, risk_hint=risk_hint)
        if risk == RiskLevel.SAFE:
            logger.info("AUTO-ALLOW SAFE action=%s desc=%s", action_name, description)
            return True

        if not self.safe_mode:
            logger.info(
                "Safe Mode is off, but action=%s remains confirmation-gated by policy.",
                action_name,
            )

        approved = False
        if self.mode == "gui" and self._gui_callback is not None:
            approved = self._confirm_gui(
                action_name, description, details, timeout_seconds=timeout_seconds
            )
        else:
            approved = self._confirm_cli(action_name, description, details)

        logger.info(
            "DECISION approved=%s mode=%s action=%s desc=%s",
            approved,
            self.mode,
            action_name,
            description,
        )
        return approved

    def _confirm_cli(self, action_name: str, description: str, details: str) -> bool:
        if self._cli_callback is not None:
            return bool(self._cli_callback(action_name, description, details))

        print(f"\n[SAFETY GATE] Confirmation required for: {action_name}")
        print(f"  Action : {description}")
        if details:
            preview = details if len(details) <= 400 else details[:400] + "..."
            print(f"  Details: {preview}")
        try:
            answer = input("  Allow this action? [y/N]: ").strip().lower()
        except EOFError:
            return False
        return answer in {"y", "yes", "allow", "confirm"}

    def _confirm_gui(
        self,
        action_name: str,
        description: str,
        details: str,
        timeout_seconds: float,
    ) -> bool:
        request_id = uuid.uuid4().hex[:12]
        pending = PendingConfirmation(
            request_id=request_id,
            action_name=action_name,
            description=description,
            details=details,
            event=threading.Event(),
        )
        with self._lock:
            self._pending[request_id] = pending

        try:
            assert self._gui_callback is not None
            self._gui_callback(request_id, action_name, description, details)
            signaled = pending.event.wait(timeout=timeout_seconds)
            if not signaled:
                logger.warning("GUI confirmation timed out for request_id=%s", request_id)
                return False
            return pending.approved
        finally:
            with self._lock:
                self._pending.pop(request_id, None)


_default_gate = SafetyGate()


def get_safety_gate() -> SafetyGate:
    """Return the process-wide SafetyGate singleton."""
    return _default_gate
