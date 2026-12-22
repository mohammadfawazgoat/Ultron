"""Phase 5 Unified Autonomous Intelligence, Decision, Error Recovery & Task Orchestrator.

Connects Phase 1 (CodebaseIndex, ArchitectureKnowledgeStore, CapabilityRegistry),
Phase 2 (research_technology, tech_knowledge freshness, TurnExecutionLedger),
Phase 3 (DevelopmentLedgerStore, run_autonomous_engineering), and
Phase 4 (integrate_and_activate_candidate, rollback, pending restart tasks)
into one coherent autonomous workflow without duplicating registries or storage.
"""

from __future__ import annotations

import json
import logging
import re
import time
from contextlib import nullcontext
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from core.architecture import ArchitectureKnowledgeStore
from core.capabilities import get_live_capabilities
from core.codebase import get_codebase_index
from core.engineering import (
    DevelopmentLedgerStore,
    _import_to_pypi_name,
    check_candidate_compatibility,
    integrate_and_activate_candidate,
    list_pending_tasks,
    record_final_task_execution,
    run_autonomous_engineering,
)
from core.execution_ledger import TurnExecutionLedger
from core.memory import MemoryStore
from core.paths import get_bundle_dir, get_source_repo_dir
from core.progress import set_progress
from core.research import infer_package_candidate
from core.safety import get_safety_gate
from core.task_runs import TaskRunStore

logger = logging.getLogger("ultron.autonomy")

UNIFIED_MODES = frozenset(
    {
        "direct_execution",
        "multi_tool_execution",
        "research_before_execution",
        "reuse_learned_knowledge",
        "repair_existing_capability",
        "modify_existing_source",
        "create_new_capability",
        "multi_file_engineering",
        "integrate_and_activate",
        "controlled_restart_resumption",
    }
)

_META_MODULES = (
    "self_engineer",
    "tech_learning",
    "capability_catalog",
    "task_management",
    "improvement_scanner",
    "dev_changelog",
    "agent_orchestrator",
)

_TOKEN_STOPWORDS = frozenset(
    {
        "the", "and", "for", "with", "into", "from", "that", "this", "what", "how",
        "can", "you", "your", "please", "ultron", "use", "using", "make", "want",
        "need", "then", "also", "about", "when", "does", "work", "tool", "tools",
        "capability", "capabilities", "feature", "task", "request", "execute",
        "get", "set", "list", "run", "show", "check", "tell", "give", "find",
        "new", "add", "create", "build", "develop", "engineer", "implement",
        "update", "modify", "upgrade", "improve", "fix", "repair", "refactor",
        "rewrite", "integrate", "promote", "approve", "activate", "research",
    }
)

_REPAIR_INTENT_RE = re.compile(
    r"\b(fix|repair|broken|failing|bug|crash|traceback|diagnose|doesn't\s+work|not\s+working|malfunction|throwing\s+errors?)\b",
    re.IGNORECASE,
)
_MODIFY_INTENT_RE = re.compile(
    r"\b(modify|improve|enhance|upgrade|refactor|rewrite|update|change\s+the\s+behavior|extend)\b",
    re.IGNORECASE,
)
_BUILD_INTENT_RE = re.compile(
    r"\b(build|create|develop|engineer|implement|learn\s+how\s+to|add\s+a\s+new|missing\s+capability|doesn't\s+exist)\b",
    re.IGNORECASE,
)
_RESEARCH_INTENT_RE = re.compile(
    r"\b(research|look\s+up|latest\s+version|documentation|official\s+docs|what\s+is\s+the\s+latest|release\s+notes|pypi)\b",
    re.IGNORECASE,
)
_MULTI_STEP_RE = re.compile(
    r"\b(and\s+then|after\s+that|followed\s+by|first\b.*\bthen\b|step\s+1|also\s+save|save\s+it|write\s+a\s+report)\b",
    re.IGNORECASE,
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _semantic_tokens(text: str) -> list[str]:
    out: list[str] = []
    for raw in re.findall(r"[A-Za-z0-9_.-]+", (text or "").lower()):
        tok = raw.strip(".-_")
        if len(tok) >= 3 and tok not in _TOKEN_STOPWORDS and tok not in out:
            out.append(tok)
    return out


def classify_tool_error(
    tool_name: str,
    args: dict[str, Any] | None,
    error_text: str,
    output: Any = None,
) -> dict[str, Any]:
    """Classify a tool or execution error into an actionable recovery strategy."""
    err = (error_text or "").strip()
    low = err.lower()
    safe_args = dict(args or {})

    # 1. Interrupted / uncertain execution (never repeat blindly)
    if any(m in low for m in ("uncertain", "interrupted before completion", "unsafe repeat")):
        return {
            "category": "uncertain_state",
            "retry_recommended": False,
            "recovery_strategy": "Verify target state with read-only inspection tools before re-attempting mutation.",
            "alternative_hint": "Use search_files, read_text_file, or list_open_windows to confirm side effects.",
            "target_package": "",
            "target_module": "",
        }

    # 2. Missing Python dependency
    mod_match = re.search(r"No module named ['\"]([A-Za-z0-9_.-]+)['\"]", err)
    if mod_match:
        mod_root = mod_match.group(1).split(".", 1)[0]
        pkg = _import_to_pypi_name(mod_root)
        return {
            "category": "missing_dependency",
            "retry_recommended": True,
            "recovery_strategy": f"Install missing PyPI dependency '{pkg}' via install_approved_dependency (SafetyGate-gated), then refresh and retry.",
            "alternative_hint": f"Call install_approved_dependency(package='{pkg}') or choose a stdlib alternative.",
            "target_package": pkg,
            "target_module": mod_root,
        }

    # 3. Environment or safety/packaged read-only limitations (do not loop uselessly)
    if any(
        m in low
        for m in (
            "packaged_readonly",
            "read-only",
            "safetygate",
            "declined",
            "operation cancelled",
            "permission denied",
            "permissionerror",
            "protected from autonomous edits",
            "no microphone",
            "integration_unavailable",
        )
    ):
        return {
            "category": "environment_limitation",
            "retry_recommended": False,
            "recovery_strategy": "Report the exact technical/environment constraint honestly; do not bypass protections or retry blindly.",
            "alternative_hint": "Check if a read-only or user-workspace alternative path is allowed.",
            "target_package": "",
            "target_module": "",
        }

    # 4. Transient network / LLM provider / anti-bot rate limit
    if any(
        m in low
        for m in (
            "429",
            "503",
            "504",
            "resource_exhausted",
            "rate_limited",
            "rate limit",
            "http 202",
            "anti-bot",
            "timeout",
            "timed out",
            "urlerror",
            "ssl_error",
            "connection reset",
        )
    ):
        return {
            "category": "provider_failure",
            "retry_recommended": True,
            "recovery_strategy": "Switch provider/model or use alternate source (multi_provider_search / lookup_pypi_package / fetch_webpage) with backoff.",
            "alternative_hint": "Reuse TurnExecutionLedger results and switch fallback provider/URL.",
            "target_package": "",
            "target_module": "",
        }

    # 5. Missing capability
    if any(
        m in low
        for m in (
            "is not registered",
            "no capability",
            "not implemented",
            "unavailable module",
        )
    ):
        return {
            "category": "missing_capability",
            "retry_recommended": True,
            "recovery_strategy": "Inspect capabilities/knowledge and invoke engineer_capability() + promote_self_change() to build and activate it.",
            "alternative_hint": f"Evaluate tool gap for '{tool_name}' cleanly via analyze_engineering_request.",
            "target_package": "",
            "target_module": "",
        }

    # 6. Broken tool implementation / import crash
    if any(
        m in low
        for m in (
            "syntaxerror",
            "nameerror",
            "attributeerror",
            "importerror",
            "zerodivisionerror",
            "failed to import",
            "assertionerror",
        )
    ):
        return {
            "category": "broken_implementation",
            "retry_recommended": True,
            "recovery_strategy": f"Inspect and repair the broken implementation of '{tool_name}' inside an isolated candidate worktree via engineer_capability().",
            "alternative_hint": "Read the module source and failing traceback, fix it in a candidate branch, verify tests, then promote.",
            "target_package": "",
            "target_module": str(safe_args.get("file_path") or ""),
        }

    # 7. Incorrect arguments / missing local file/window target
    if any(
        m in low
        for m in (
            "file not found",
            "directory not found",
            "does not exist",
            "invalid path",
            "valueerror",
            "typeerror",
            "unexpected keyword",
            "required positional",
            "no open window",
            "no process found",
        )
    ):
        return {
            "category": "invalid_arguments",
            "retry_recommended": True,
            "recovery_strategy": f"Inspect active windows/files/parameter types and adjust arguments for '{tool_name}' before retrying once.",
            "alternative_hint": "Use search_files, list_open_windows, or get_task_plan to verify target names.",
            "target_package": "",
            "target_module": "",
        }

    return {
        "category": "runtime_error",
        "retry_recommended": False,
        "recovery_strategy": "Analyze the traceback, verify preconditions, or switch to an alternative capability/research path.",
        "alternative_hint": str(output)[:200] if output else "",
        "target_package": "",
        "target_module": "",
    }


def gather_unified_knowledge_context(
    request: str,
    *,
    memory: MemoryStore | None = None,
) -> dict[str, Any]:
    """Retrieve unified Phase 1-4 state across capabilities, architecture knowledge, dev ledger, and task runs."""
    owns_mem = memory is None
    mem = memory or MemoryStore()
    try:
        from core.brain import LAST_TOOL_LOAD_ERRORS

        pre_load_errors = dict(LAST_TOOL_LOAD_ERRORS)
        repo_root = get_source_repo_dir()
        inspect_root = repo_root.resolve() if repo_root is not None else get_bundle_dir().resolve()
        idx = get_codebase_index(inspect_root)
        idx.refresh()

        caps = get_live_capabilities(query="", include_retired=False, refresh=False)
        if not caps:
            caps = get_live_capabilities(query="", include_retired=False, refresh=True)
        if not caps:
            from core.brain import LAST_TOOL_LOAD_ERRORS, discover_tools
            from core.capabilities import capabilities_from_functions

            caps = capabilities_from_functions(
                discover_tools("tools"),
                memory=mem,
                load_errors=LAST_TOOL_LOAD_ERRORS,
            )
        tokens = _semantic_tokens(request)
        active_caps: list[dict[str, Any]] = []
        unavailable_caps: list[dict[str, Any]] = []

        for cap in caps:
            status = str(cap.get("status", ""))
            hay = f"{cap.get('name', '')} {cap.get('module', '')} {cap.get('description', '')}".lower()
            is_meta = any(meta in str(cap.get("module", "")) for meta in _META_MODULES)
            if status == "unavailable":
                unavailable_caps.append(cap)
                continue
            if status == "active" and not is_meta:
                hits = sum(1 for tok in tokens if tok in hay)
                name_hits = sum(1 for tok in tokens if tok in str(cap.get("name", "")).lower())
                if hits >= 1:
                    active_caps.append({**cap, "_score": name_hits * 3 + hits})

        active_caps.sort(key=lambda item: -int(item.get("_score", 0)))
        for item in active_caps:
            item.pop("_score", None)

        arch = ArchitectureKnowledgeStore(memory=mem)
        fresh_tech = [
            {
                "key": e.get("key"),
                "title": e.get("title"),
                "verification_status": e.get("verification_status"),
                "retrieved_at": e.get("retrieved_at"),
                "sources": (e.get("data") or {}).get("sources", [])[:3],
                "summary": str((e.get("data") or {}).get("summary", ""))[:280],
            }
            for e in arch.list_technical_knowledge(
                query=request, category="tech_knowledge", include_stale=False, limit=4
            )
            if not e.get("needs_revalidation")
        ]
        stale_tech = [
            {
                "key": e.get("key"),
                "title": e.get("title"),
                "verification_status": e.get("verification_status"),
                "age_days": e.get("age_days"),
            }
            for e in arch.list_technical_knowledge(
                query=request, category="tech_knowledge", include_stale=True, limit=4
            )
            if e.get("needs_revalidation")
        ]
        impl_specs = [
            {
                "key": e.get("key"),
                "title": e.get("title"),
                "verification_status": e.get("verification_status"),
                "new_modules": (e.get("data") or {}).get("new_modules_needed", []),
                "existing_modules": (e.get("data") or {}).get("existing_modules_to_modify", []),
            }
            for e in arch.list_technical_knowledge(
                query=request, category="impl_spec", include_stale=True, limit=3
            )
        ]
        error_patterns = [
            {
                "key": e.get("key"),
                "title": e.get("title"),
                "content": str(e.get("content", ""))[:320],
            }
            for e in arch.retrieve_relevant(request, category="error_pattern", limit=3)
        ]
        discoveries = [
            {
                "key": e.get("key"),
                "title": e.get("title"),
                "content": str(e.get("content", ""))[:280],
            }
            for e in arch.retrieve_relevant(request, category="discovery", limit=3)
        ]

        dev_ledger = DevelopmentLedgerStore(memory=mem)
        dev_history = dev_ledger.find_reusable_runs(request, limit=5)

        task_store = TaskRunStore(memory=mem)
        active_tasks = task_store.list_active(limit=10)
        pending_restart = list_pending_tasks(memory=mem, status="pending_restart")

        related_modules = [
            {"path": m.get("path"), "summary": m.get("summary"), "score": m.get("score")}
            for m in idx.locate_implementation(request, limit=6)
        ]

        return {
            "repo_root": str(repo_root) if repo_root else "",
            "editable_checkout": bool(repo_root and (repo_root / ".git").exists()),
            "topic_terms": tokens,
            "inferred_package": infer_package_candidate(request),
            "active_capabilities": active_caps[:8],
            "unavailable_capabilities": unavailable_caps[:6],
            "load_errors": {**pre_load_errors, **dict(LAST_TOOL_LOAD_ERRORS)},
            "related_modules": related_modules,
            "fresh_knowledge": fresh_tech,
            "stale_knowledge": stale_tech,
            "impl_specs": impl_specs,
            "error_patterns": error_patterns,
            "discoveries": discoveries,
            "reusable_runs": dev_history.get("reusable_runs") or [],
            "awaiting_candidates": dev_history.get("awaiting_candidates") or [],
            "repaired_modules": dev_history.get("repaired_modules") or [],
            "failed_runs": dev_history.get("failed_or_rolled_back_runs") or [],
            "pending_restart_tasks": pending_restart,
            "active_tasks": active_tasks,
        }
    finally:
        if owns_mem:
            mem.close()


def _build_default_subtasks(mode: str, request: str, ctx: dict[str, Any]) -> list[dict[str, Any]]:
    """Construct an ordered, dependency-aware execution plan for the chosen mode."""
    caps = [str(c.get("name", "")) for c in ctx.get("active_capabilities") or [] if c.get("name")]
    mods = [str(m.get("path", "")) for m in ctx.get("related_modules") or [] if m.get("path")]

    if mode == "controlled_restart_resumption":
        return [
            {"index": 1, "title": "Verify loaded post-restart runtime state", "kind": "verify", "depends_on": []},
            {"index": 2, "title": "Resume and execute persisted pending request", "kind": "execute", "depends_on": [1]},
            {"index": 3, "title": "Record verified task completion", "kind": "record", "depends_on": [2]},
        ]
    if mode == "integrate_and_activate":
        cand = (ctx.get("awaiting_candidates") or [{}])[0]
        cid = str(cand.get("change_id") or "")
        return [
            {"index": 1, "title": f"Promote & activate candidate {cid}", "kind": "integrate", "depends_on": [], "requires_approval": True},
            {"index": 2, "title": "Execute original request using activated capability", "kind": "execute", "depends_on": [1]},
            {"index": 3, "title": "Persist verified discovery and outcome", "kind": "record", "depends_on": [2]},
        ]
    if mode == "direct_execution":
        target = caps[0] if caps else "matching capability"
        return [
            {"index": 1, "title": f"Execute request directly using {target}", "kind": "execute", "depends_on": []},
            {"index": 2, "title": "Verify execution result", "kind": "verify", "depends_on": [1]},
        ]
    if mode == "reuse_learned_knowledge":
        return [
            {"index": 1, "title": "Load verified technical knowledge & specs from store", "kind": "reuse_knowledge", "depends_on": []},
            {"index": 2, "title": "Execute or apply solution without duplicate research", "kind": "execute", "depends_on": [1]},
            {"index": 3, "title": "Verify result", "kind": "verify", "depends_on": [2]},
        ]
    if mode == "research_before_execution":
        return [
            {"index": 1, "title": "Research authoritative official documentation", "kind": "research", "depends_on": []},
            {"index": 2, "title": "Persist verified technical knowledge & spec", "kind": "save_knowledge", "depends_on": [1]},
            {"index": 3, "title": "Execute original request using verified facts", "kind": "execute", "depends_on": [1, 2]},
        ]
    if mode == "repair_existing_capability":
        target_mod = mods[0] if mods else (caps[0] if caps else "failing module")
        return [
            {"index": 1, "title": f"Diagnose & repair {target_mod} in isolated worktree", "kind": "engineer", "depends_on": []},
            {"index": 2, "title": "Validate, approve, integrate & activate repaired module", "kind": "integrate", "depends_on": [1], "requires_approval": True},
            {"index": 3, "title": "Execute original request & verify behavior", "kind": "execute", "depends_on": [2]},
            {"index": 4, "title": "Persist recovery & fix pattern", "kind": "record", "depends_on": [3]},
        ]
    if mode in {"create_new_capability", "modify_existing_source", "multi_file_engineering"}:
        steps: list[dict[str, Any]] = []
        if not ctx.get("fresh_knowledge") and ctx.get("inferred_package"):
            steps.append({"index": 1, "title": "Research required library/API documentation", "kind": "research", "depends_on": []})
        eng_idx = len(steps) + 1
        steps.append(
            {
                "index": eng_idx,
                "title": f"Engineer & test implementation ({mode})",
                "kind": "engineer",
                "depends_on": [1] if eng_idx == 2 else [],
            }
        )
        int_idx = eng_idx + 1
        steps.append(
            {
                "index": int_idx,
                "title": "Approve, integrate & activate validated candidate",
                "kind": "integrate",
                "depends_on": [eng_idx],
                "requires_approval": True,
            }
        )
        exe_idx = int_idx + 1
        steps.append({"index": exe_idx, "title": "Execute original request & verify result", "kind": "execute", "depends_on": [int_idx]})
        steps.append({"index": exe_idx + 1, "title": "Record verified discovery", "kind": "record", "depends_on": [exe_idx]})
        return steps

    # multi_tool_execution
    return [
        {"index": 1, "title": "Evaluate available tools & reused knowledge for each subtask", "kind": "plan", "depends_on": []},
        {"index": 2, "title": "Execute dependent subtasks in order (building any missing step)", "kind": "execute", "depends_on": [1]},
        {"index": 3, "title": "Verify final combined outcome & store knowledge", "kind": "record", "depends_on": [2]},
    ]


def _llm_classify_request(request: str, ctx: dict[str, Any], brain: Any) -> dict[str, Any] | None:
    """Use configured Gemini client to classify complex requests semantically (falls back cleanly if unavailable)."""
    client = getattr(brain, "_client", None)
    model_name = getattr(brain, "model_name", "")
    if client is None or not model_name:
        return None
    # Skip LLM pre-classification if client is a mocked test double without models.generate_content
    models_api = getattr(client, "models", None)
    gen_fn = getattr(models_api, "generate_content", None)
    if not callable(gen_fn):
        return None
    try:
        from google.genai import types

        brief_ctx = {
            "active_capabilities": [
                {"name": c.get("name"), "module": c.get("module"), "description": c.get("description", "")[:120]}
                for c in (ctx.get("active_capabilities") or [])[:6]
            ],
            "broken_modules": list((ctx.get("load_errors") or {}).keys()),
            "unavailable_capabilities": [u.get("name") for u in (ctx.get("unavailable_capabilities") or [])[:4]],
            "fresh_knowledge": [k.get("title") for k in (ctx.get("fresh_knowledge") or [])],
            "stale_knowledge": [k.get("title") for k in (ctx.get("stale_knowledge") or [])],
            "reusable_runs": [r.get("request") for r in (ctx.get("reusable_runs") or [])[:3]],
            "awaiting_candidates": [c.get("change_id") for c in (ctx.get("awaiting_candidates") or [])[:2]],
            "pending_restart_tasks": len(ctx.get("pending_restart_tasks") or []),
            "inferred_package": ctx.get("inferred_package", ""),
        }
        prompt = (
            "Classify this Ultron user request into ONE JSON object.\n"
            f"Valid primary_mode values: {sorted(UNIFIED_MODES)}.\n"
            "Fields: primary_mode (str), rationale (str), requires_research (bool), "
            "requires_engineering (bool), subtasks (list of {title, kind, depends_on}).\n"
            "Rules:\n"
            "- Prefer direct_execution if active_capabilities cover the request.\n"
            "- Prefer reuse_learned_knowledge if fresh_knowledge satisfies research.\n"
            "- Prefer repair_existing_capability if broken_modules or unavailable_capabilities match.\n"
            f"REQUEST: {request}\nCONTEXT: {json.dumps(brief_ctx, ensure_ascii=True)}"
        )
        cfg = types.GenerateContentConfig(temperature=0.1, max_output_tokens=512)
        resp = gen_fn(model=model_name, contents=prompt, config=cfg)
        raw = (getattr(resp, "text", None) or "").strip()
        m = re.search(r"\{.*\}", raw, re.DOTALL)
        if not m:
            return None
        parsed = json.loads(m.group(0))
        mode = str(parsed.get("primary_mode", "")).strip()
        if mode not in UNIFIED_MODES:
            return None
        return parsed
    except Exception as exc:
        logger.debug("Semantic LLM classifier fallback: %s", exc)
        return None


def evaluate_unified_request(
    request: str,
    *,
    memory: MemoryStore | None = None,
    brain: Any = None,
    allow_llm_planning: bool = False,
) -> dict[str, Any]:
    """Unified Phase 5 Decision Engine across direct tools, knowledge reuse, research, repair, integration, and resumption."""
    cleaned = " ".join((request or "").split())
    if not cleaned:
        return {"error": "Request must not be empty."}

    ctx = gather_unified_knowledge_context(cleaned, memory=memory)
    tokens = ctx["topic_terms"]
    active_caps = ctx["active_capabilities"]
    load_errors = ctx["load_errors"]
    unavail_caps = ctx["unavailable_capabilities"]
    fresh_knowledge = ctx["fresh_knowledge"]
    stale_knowledge = ctx["stale_knowledge"]
    awaiting = ctx["awaiting_candidates"]
    reusable_runs = ctx["reusable_runs"]
    pending_restart = ctx["pending_restart_tasks"]
    related_mods = ctx["related_modules"]
    pkg = ctx["inferred_package"]

    broken_matches = [
        mod for mod in list(load_errors) + [str(u.get("module", "")) for u in unavail_caps]
        if mod and any(tok in mod.lower() for tok in tokens)
    ]

    primary_mode = ""
    rationale = ""
    requires_research = False
    requires_engineering = False
    requires_approval = False

    # 1. Pending controlled restart resumption for matching request
    for pt in pending_restart:
        pt_req = str(pt.get("original_request", "")).lower()
        if pt_req and sum(1 for tok in tokens if tok in pt_req) >= max(1, len(tokens) // 2):
            primary_mode = "controlled_restart_resumption"
            rationale = f"Pending post-restart task {pt.get('task_id')} awaits execution verification."
            break

    # 2. Broken / unavailable matching module takes priority over building duplicates
    if not primary_mode and (broken_matches or (_REPAIR_INTENT_RE.search(cleaned) and (active_caps or related_mods or not _BUILD_INTENT_RE.search(cleaned)))):
        primary_mode = "repair_existing_capability"
        requires_engineering = True
        requires_approval = True
        rationale = (
            f"Detected broken/unavailable module(s) {broken_matches} or explicit repair goal."
            if broken_matches
            else "Request diagnoses/repairs an existing implementation."
        )

    # 3. Existing validated awaiting_approval candidate directly matching request
    if not primary_mode and awaiting and any(w in cleaned.lower() for w in ("promote", "approve", "integrate", "activate")):
        primary_mode = "integrate_and_activate"
        requires_approval = True
        rationale = f"Validated candidate {awaiting[0].get('change_id')} is awaiting promotion and activation."

    # 4. Optional semantic LLM classifier when enabled and connected to a real client
    llm_plan: dict[str, Any] | None = None
    if not primary_mode and allow_llm_planning and brain is not None:
        llm_plan = _llm_classify_request(cleaned, ctx, brain)
        if llm_plan:
            candidate_mode = str(llm_plan["primary_mode"])
            # Ground LLM mode against factual inventory so healthy broken checks / fresh knowledge hold
            if candidate_mode == "research_before_execution" and fresh_knowledge and not stale_knowledge:
                candidate_mode = "reuse_learned_knowledge"
            elif candidate_mode == "create_new_capability" and active_caps and len(active_caps[0].get("name", "")) > 0:
                top_name = str(active_caps[0].get("name", "")).lower()
                if any(tok in top_name for tok in tokens) and not _BUILD_INTENT_RE.search(cleaned) and not _MULTI_STEP_RE.search(cleaned):
                    candidate_mode = "direct_execution"
            primary_mode = candidate_mode
            rationale = str(llm_plan.get("rationale") or "Semantic decision grounded against live capabilities & knowledge.")
            requires_research = bool(llm_plan.get("requires_research", candidate_mode == "research_before_execution"))
            requires_engineering = bool(
                llm_plan.get(
                    "requires_engineering",
                    candidate_mode in {"repair_existing_capability", "modify_existing_source", "create_new_capability", "multi_file_engineering"},
                )
            )
            requires_approval = requires_engineering or candidate_mode == "integrate_and_activate"

    # 5. Deterministic multi-signal decision engine (capability coverage + knowledge freshness + dev history)
    if not primary_mode:
        top_cap = active_caps[0] if active_caps else None
        top_hay = (
            f"{top_cap.get('name', '')} {top_cap.get('module', '')} {top_cap.get('description', '')}".lower()
            if top_cap
            else ""
        )
        top_name_hits = sum(1 for t in tokens if top_cap and t in str(top_cap.get("name", "")).lower())
        top_total_hits = sum(1 for t in tokens if t in top_hay)
        active_cap_names = {str(c.get("name", "")).lower() for c in active_caps if c.get("name")}
        explicit_cap_called = any(re.search(rf"\b{re.escape(nm)}\b", cleaned, re.IGNORECASE) for nm in active_cap_names)
        explicit_new_cap_build = bool(
            re.search(
                r"\b(create|build|develop|engineer|implement|add)\s+(?:a\s+)?new\s+(?:capability|tool|feature|module|function)\b",
                cleaned,
                re.IGNORECASE,
            )
        )
        strong_cap_match = bool(
            top_cap
            and not (explicit_new_cap_build and not explicit_cap_called)
            and (top_name_hits >= 1 or (top_total_hits >= 2 and not _BUILD_INTENT_RE.search(cleaned)))
        )
        matched_distinct_modules = {
            str(c.get("module", ""))
            for c in active_caps
            if any(t in str(c.get("name", "")).lower() for t in tokens) and c.get("module")
        }
        is_multi = bool(_MULTI_STEP_RE.search(cleaned)) or (
            len(matched_distinct_modules) >= 2 and len(tokens) >= 6
        )
        explicit_modify = bool(_MODIFY_INTENT_RE.search(cleaned)) and bool(related_mods)
        explicit_build = bool(_BUILD_INTENT_RE.search(cleaned))
        explicit_research = bool(_RESEARCH_INTENT_RE.search(cleaned))

        if explicit_modify and not explicit_build:
            primary_mode = "modify_existing_source"
            requires_engineering = True
            requires_approval = True
            rationale = f"Existing module(s) {[m['path'] for m in related_mods[:3]]} should be updated rather than replaced."
        elif explicit_research and not explicit_build and fresh_knowledge and not stale_knowledge and not _MULTI_STEP_RE.search(cleaned):
            primary_mode = "reuse_learned_knowledge"
            rationale = f"Fresh verified technical knowledge ({fresh_knowledge[0]['key']}) already covers this topic."
        elif (explicit_research or (pkg and not active_caps)) and not fresh_knowledge and not explicit_build:
            primary_mode = "research_before_execution"
            requires_research = True
            rationale = "Unfamiliar library/facts lack fresh verified knowledge; official research required first."
        elif explicit_build and not strong_cap_match:
            named_py_files = re.findall(r"[A-Za-z0-9_/]+\.py\b", cleaned)
            explicit_core_refs = [
                tok for tok in tokens
                if tok in {"brain", "research", "architecture", "capabilities", "execution_ledger", "task_runs", "orchestrator", "codebase", "memory", "updater"}
            ]
            is_multi_file = (
                len(named_py_files) >= 2
                or len(explicit_core_refs) >= 2
                or bool(re.search(r"\b(across|integration|workflow|architecture|pipeline|multiple\s+modules)\b", cleaned, re.IGNORECASE))
            )
            primary_mode = "multi_file_engineering" if is_multi_file else "create_new_capability"
            requires_engineering = True
            requires_approval = True
            requires_research = not bool(fresh_knowledge) and bool(pkg or _RESEARCH_INTENT_RE.search(cleaned))
            rationale = "Required capability does not currently exist; engineering in an isolated worktree."
        elif is_multi:
            primary_mode = "multi_tool_execution"
            requires_research = bool(explicit_research or (pkg and not fresh_knowledge))
            requires_engineering = bool(explicit_build)
            requires_approval = requires_engineering
            rationale = "Complex multi-step goal spans ordered subtasks and dependencies."
        elif strong_cap_match or reusable_runs:
            primary_mode = "direct_execution"
            rationale = (
                f"Existing healthy capability '{top_cap['name']}' matches the request directly."
                if top_cap
                else "Reusable previously activated run covers the request."
            )
        elif fresh_knowledge and not stale_knowledge:
            primary_mode = "reuse_learned_knowledge"
            rationale = f"Reusing verified cached knowledge ({fresh_knowledge[0]['key']})."
        elif pkg or stale_knowledge:
            primary_mode = "research_before_execution"
            requires_research = True
            rationale = "Knowledge gap or stale technical entry detected; researching primary documentation first."
        else:
            primary_mode = "create_new_capability"
            requires_engineering = True
            requires_approval = True
            rationale = "No matching active capability found; new capability engineering needed."

    subtasks = (
        list(llm_plan["subtasks"])
        if isinstance(llm_plan, dict) and isinstance(llm_plan.get("subtasks"), list) and llm_plan["subtasks"]
        else _build_default_subtasks(primary_mode, cleaned, ctx)
    )
    # Normalize subtask structure
    normalized_steps: list[dict[str, Any]] = []
    for idx, step in enumerate(subtasks[:12], 1):
        if isinstance(step, dict):
            normalized_steps.append(
                {
                    "index": idx,
                    "title": str(step.get("title") or f"Step {idx}")[:450],
                    "kind": str(step.get("kind") or "execute"),
                    "depends_on": list(step.get("depends_on") or []),
                    "requires_approval": bool(step.get("requires_approval", False)),
                }
            )
        else:
            normalized_steps.append({"index": idx, "title": str(step)[:450], "kind": "execute", "depends_on": [], "requires_approval": False})

    return {
        "request": cleaned,
        "primary_mode": primary_mode,
        "rationale": rationale,
        "requires_research": requires_research,
        "requires_engineering": requires_engineering,
        "requires_approval": requires_approval,
        "matched_capabilities": [c.get("name") for c in active_caps[:6]],
        "broken_modules": broken_matches,
        "reused_knowledge_keys": [k.get("key") for k in fresh_knowledge],
        "stale_knowledge_keys": [k.get("key") for k in stale_knowledge],
        "reusable_dev_runs": [r.get("run_id") for r in reusable_runs],
        "awaiting_candidates": [c.get("change_id") for c in awaiting],
        "failed_dev_runs": [f.get("run_id") for f in ctx["failed_runs"]],
        "subtasks": normalized_steps,
        "estimated_budget": {
            "max_steps": 24,
            "max_retries": 2,
            "timeout_seconds": 300 if requires_engineering else 120,
        },
        "context_snapshot": ctx,
    }


def record_verified_outcome(
    request: str,
    *,
    decision: dict[str, Any],
    verified: bool,
    output_summary: str,
    tools_used: list[str] | None = None,
    recoveries: list[dict[str, Any]] | None = None,
    dev_run_id: str = "",
    memory: MemoryStore | None = None,
) -> dict[str, Any]:
    """Persist verified task discoveries and recovery patterns (never storing unverified claims as fact)."""
    if not verified:
        return {"recorded": False, "reason": "Outcome not verified; skipping discovery persistence."}

    owns_mem = memory is None
    mem = memory or MemoryStore()
    try:
        arch = ArchitectureKnowledgeStore(memory=mem)
        discovery = arch.record(
            title=f"Verified solution: {request[:80]}",
            content=(
                f"Request: {request[:500]}\n"
                f"Strategy: {decision.get('primary_mode', 'unknown')}\n"
                f"Tools Used: {', '.join(tools_used or []) or 'direct'}\n"
                f"Verified Output: {output_summary[:600]}"
            ),
            category="discovery",
            related_modules=[m.get("path") for m in (decision.get("context_snapshot") or {}).get("related_modules", []) if m.get("path")][:5],
        )
        for rec in recoveries or []:
            arch.record_recovery_pattern(
                str(rec.get("tool") or "autonomy"),
                str(rec.get("error") or rec.get("category") or "error"),
                str(rec.get("strategy") or "recovered"),
                outcome="recovered",
            )
        if dev_run_id:
            record_final_task_execution(
                dev_run_id,
                executed=True,
                status="completed",
                output=output_summary,
                verified=True,
                memory=mem,
            )
        return {"recorded": True, "discovery_key": discovery.get("key", "")}
    finally:
        if owns_mem:
            mem.close()


class AutonomousOrchestrator:
    """Bounded, resumable Phase 5 orchestrator unifying planning, research, engineering, approval, and execution."""

    def __init__(self, brain: Any, *, memory: MemoryStore | None = None) -> None:
        self.brain = brain
        self.memory = memory or getattr(brain, "memory", None) or MemoryStore()
        self._owns_memory = getattr(brain, "memory", None) is None and memory is None

    def close(self) -> None:
        if self._owns_memory:
            self.memory.close()

    def _next_step_by_kind(self, plan: dict[str, Any], kinds: tuple[str, ...]) -> dict[str, Any] | None:
        for step in plan.get("steps") or []:
            if step.get("status") in {"pending", "in_progress", "awaiting_approval"}:
                desc = str(step.get("description", "")).lower()
                if any(k in desc for k in kinds):
                    return step
        return None

    def run_goal(
        self,
        request: str,
        *,
        safety_gate: Any = None,
        max_steps: int = 24,
        max_retries: int = 2,
        timeout_seconds: int = 300,
        allow_llm_planning: bool = True,
        stop_after_step_index: int | None = None,
    ) -> dict[str, Any]:
        """Plan and run a complete autonomous goal cleanly with checkpointing and bounded recovery."""
        cleaned = " ".join((request or "").split())
        if not cleaned:
            return {"status": "error", "error": "Goal must not be empty."}

        decision = evaluate_unified_request(
            cleaned,
            memory=self.memory,
            brain=self.brain,
            allow_llm_planning=allow_llm_planning,
        )
        task_store = TaskRunStore(memory=self.memory)
        step_texts = [f"[{s['kind']}] {s['title']}" for s in decision["subtasks"]]
        plan = task_store.create(
            cleaned,
            step_texts,
            metadata={
                "primary_mode": decision["primary_mode"],
                "rationale": decision["rationale"],
                "subtasks": decision["subtasks"],
                "budget": {"max_steps": max_steps, "max_retries": max_retries, "timeout_seconds": timeout_seconds},
                "dev_run_id": "",
                "change_id": (decision.get("awaiting_candidates") or [""])[0],
                "matched_capabilities": list(decision.get("matched_capabilities") or []),
                "ledger_state": {},
                "artifacts": {},
                "recoveries": [],
            },
        )
        return self._drive_plan(
            plan["run_id"],
            safety_gate=safety_gate,
            timeout_seconds=timeout_seconds,
            stop_after_step_index=stop_after_step_index,
        )

    def resume_task(
        self,
        run_id: str,
        *,
        safety_gate: Any = None,
        timeout_seconds: int = 300,
    ) -> dict[str, Any]:
        """Resume an interrupted, paused, or awaiting_approval task from its last checkpointed step & ledger."""
        return self._drive_plan(run_id, safety_gate=safety_gate, timeout_seconds=timeout_seconds)

    def _drive_plan(
        self,
        run_id: str,
        *,
        safety_gate: Any = None,
        timeout_seconds: int = 300,
        stop_after_step_index: int | None = None,
    ) -> dict[str, Any]:
        task_store = TaskRunStore(memory=self.memory)
        plan = task_store.get(run_id)
        if plan is None:
            return {"status": "error", "error": f"Task run '{run_id}' was not found."}
        if plan.get("status") == "completed":
            return {"status": "completed", "run_id": run_id, "summary": plan.get("summary", ""), "plan": plan}

        gate = safety_gate or get_safety_gate()
        meta = dict(plan.get("metadata") or {})
        subtasks = list(meta.get("subtasks") or [])
        artifacts = dict(meta.get("artifacts") or {})
        recoveries = list(meta.get("recoveries") or [])
        budget = dict(meta.get("budget") or {})
        raw_max_steps = budget.get("max_steps")
        max_steps = 24 if raw_max_steps is None else max(0, int(raw_max_steps))
        raw_timeout = int(timeout_seconds)
        deadline = time.monotonic() + max(0, raw_timeout)
        original_request = str(plan.get("goal") or "")

        ledger_state = meta.get("ledger_state") or {}
        ledger = (
            TurnExecutionLedger.from_state(ledger_state, max_steps_default=max_steps)
            if isinstance(ledger_state, dict) and ledger_state.get("entries")
            else TurnExecutionLedger(max_steps=max_steps)
        )

        def _checkpoint_ledger(active_ledger: TurnExecutionLedger) -> None:
            task_store.checkpoint(
                run_id,
                metadata_updates={"ledger_state": active_ledger.export_state(), "artifacts": artifacts, "recoveries": recoveries},
            )

        steps = list(plan.get("steps") or [])
        executed_count = 0
        for idx, step in enumerate(steps):
            if stop_after_step_index is not None and int(step["index"]) > int(stop_after_step_index):
                task_store.checkpoint(run_id, status="interrupted", summary="Interrupted after checkpointed step.")
                return {
                    "status": "interrupted",
                    "run_id": run_id,
                    "completed_steps": [s["index"] for s in task_store.get(run_id)["steps"] if s["status"] == "completed"],
                    "plan": task_store.get(run_id),
                }

            if step.get("status") == "completed":
                continue

            if executed_count >= max_steps or time.monotonic() >= deadline or ledger.remaining_rounds() <= 0:
                task_store.update_step(run_id, step["index"], "blocked", "Task budget or timeout exhausted.")
                task_store.checkpoint(run_id, status="paused", metadata_updates={"ledger_state": ledger.export_state()})
                return {"status": "partial", "run_id": run_id, "reason": "budget_or_timeout_exhausted", "plan": task_store.get(run_id)}
            executed_count += 1

            sub_meta = subtasks[idx] if idx < len(subtasks) else {}
            kind = str(sub_meta.get("kind") or "execute")
            deps = [int(d) for d in (sub_meta.get("depends_on") or [])]
            cur_steps = {int(s["index"]): s for s in (task_store.get(run_id) or {}).get("steps", [])}
            if any(cur_steps.get(d, {}).get("status") != "completed" for d in deps):
                task_store.update_step(run_id, step["index"], "blocked", f"Waiting for prerequisite step(s): {deps}")
                return {"status": "blocked", "run_id": run_id, "plan": task_store.get(run_id)}

            task_store.update_step(run_id, step["index"], "in_progress", "")
            set_progress(f"Step {step['index']}/{len(steps)}: {step['description'][:48]}", active=True)

            try:
                if kind == "reuse_knowledge":
                    ctx = gather_unified_knowledge_context(original_request, memory=self.memory)
                    artifacts["reused_knowledge"] = ctx.get("fresh_knowledge") or []
                    task_store.update_step(
                        run_id,
                        step["index"],
                        "completed",
                        f"Reused {len(artifacts['reused_knowledge'])} verified knowledge entry/entries.",
                    )

                elif kind == "research":
                    from tools.tech_learning import research_technology

                    pkg = infer_package_candidate(original_request)
                    res = research_technology(original_request[:180], package_name=pkg, max_pages=2)
                    artifacts["research"] = res
                    if res.get("error"):
                        task_store.update_step(run_id, step["index"], "failed", str(res["error"]))
                        return {"status": "failed", "run_id": run_id, "error": res["error"], "plan": task_store.get(run_id)}
                    task_store.update_step(
                        run_id,
                        step["index"],
                        "completed",
                        f"Researched via {len(res.get('fetched_pages') or [])} page(s); status={res.get('verification_status')}.",
                    )

                elif kind == "save_knowledge":
                    research = artifacts.get("research") or {}
                    if research and research.get("verification_status") in {"verified", "partial"}:
                        from tools.tech_learning import save_learned_knowledge

                        pages = research.get("fetched_pages") or []
                        sources = [p.get("url") for p in pages if p.get("verified") and p.get("url")]
                        saved = save_learned_knowledge(
                            topic=str(research.get("package_name") or research.get("topic") or original_request[:60]),
                            summary=str((pages[0].get("content") if pages else "") or original_request)[:300],
                            how_it_works="Researched autonomously from primary documentation sources.",
                            dependencies=[str(research.get("package_name"))] if research.get("package_name") else [],
                            installation=str((research.get("pypi_metadata") or {}).get("install_command") or ""),
                            key_apis=[],
                            sources=sources,
                            verification_status=str(research.get("verification_status") or "partial"),
                        )
                        artifacts["saved_knowledge_key"] = saved.get("key", "")
                    task_store.update_step(run_id, step["index"], "completed", f"Saved knowledge key={artifacts.get('saved_knowledge_key', 'none')}.")

                elif kind == "engineer":
                    eng = run_autonomous_engineering(
                        original_request,
                        verify_full_suite=False,
                        safety_gate=gate,
                    )
                    if eng.get("status") == "reused_existing":
                        artifacts["reused_existing"] = eng
                        task_store.update_step(run_id, step["index"], "completed", "Existing capability covers request cleanly.")
                    elif eng.get("status") == "validated":
                        meta["dev_run_id"] = eng.get("run_id", "")
                        meta["change_id"] = eng.get("change_id", "")
                        artifacts["engineering"] = eng
                        task_store.checkpoint(run_id, metadata_updates={"dev_run_id": meta["dev_run_id"], "change_id": meta["change_id"], "artifacts": artifacts})
                        task_store.update_step(run_id, step["index"], "completed", f"Candidate {meta['change_id']} validated.")
                    else:
                        err = str(eng.get("error") or eng.get("remaining_limitations") or eng.get("status"))
                        task_store.update_step(run_id, step["index"], "failed", err[:400])
                        return {"status": "failed", "run_id": run_id, "error": err, "plan": task_store.get(run_id)}

                elif kind == "integrate":
                    cid = str(meta.get("change_id") or "")
                    if not cid and artifacts.get("reused_existing"):
                        task_store.update_step(run_id, step["index"], "completed", "No candidate integration needed; existing capability active.")
                        continue
                    prom = integrate_and_activate_candidate(
                        cid,
                        verify_regression=True,
                        original_request=original_request,
                        safety_gate=gate,
                    )
                    artifacts["integration"] = prom
                    if prom.get("status") == "denied":
                        task_store.update_step(run_id, step["index"], "awaiting_approval", "Promotion awaiting operator approval.")
                        task_store.checkpoint(run_id, status="awaiting_approval", metadata_updates={"artifacts": artifacts})
                        return {"status": "awaiting_approval", "run_id": run_id, "change_id": cid, "plan": task_store.get(run_id)}
                    if prom.get("integration_state") == "restart_required":
                        task_store.update_step(run_id, step["index"], "completed", "Integrated; controlled restart required before execution.")
                        task_store.checkpoint(run_id, status="paused", metadata_updates={"artifacts": artifacts})
                        return {
                            "status": "restart_required",
                            "run_id": run_id,
                            "change_id": cid,
                            "pending_task_id": prom.get("pending_task_id", ""),
                            "restart_reason": prom.get("restart_reason", ""),
                            "plan": task_store.get(run_id),
                        }
                    if prom.get("status") != "promoted":
                        reason = str(prom.get("reason") or prom.get("message") or prom.get("status"))
                        task_store.update_step(run_id, step["index"], "failed", reason[:400])
                        return {"status": prom.get("status", "failed"), "run_id": run_id, "reason": reason, "plan": task_store.get(run_id)}
                    task_store.update_step(run_id, step["index"], "completed", f"Activated {prom.get('activated_capabilities')}.")

                elif kind == "plan":
                    ctx = gather_unified_knowledge_context(original_request, memory=self.memory)
                    artifacts["reused_knowledge"] = ctx.get("fresh_knowledge") or []
                    artifacts["matched_tools"] = [c.get("name") for c in (ctx.get("active_capabilities") or [])[:6]]
                    task_store.update_step(
                        run_id,
                        step["index"],
                        "completed",
                        f"Prepared plan with {len(artifacts['matched_tools'])} tool(s) and {len(artifacts['reused_knowledge'])} knowledge hit(s).",
                    )

                elif kind in {"execute", "verify"}:
                    prior_notes = ""
                    if artifacts.get("reused_knowledge"):
                        prior_notes += f"\n[REUSED KNOWLEDGE: {json.dumps(artifacts['reused_knowledge'], default=str)[:800]}]"
                    if artifacts.get("research"):
                        prior_notes += f"\n[RESEARCH BRIEF: {json.dumps(artifacts['research'].get('verification_status'))}]"
                    activated_caps = (artifacts.get("integration") or {}).get("activated_capabilities") or []
                    if activated_caps:
                        prior_notes += (
                            f"\n[NEWLY ACTIVATED CAPABILITIES: {', '.join(str(c) for c in activated_caps)} — "
                            "invoke the activated capability directly to fulfill the request.]"
                        )
                    elif meta.get("matched_capabilities") and meta.get("primary_mode") in {"direct_execution", "multi_tool_execution"}:
                        prior_notes += (
                            f"\n[AVAILABLE TOOLS: {', '.join(str(c) for c in meta['matched_capabilities'][:5])} — "
                            "invoke the required registered tool function(s) directly.]"
                        )
                    if kind == "verify" and artifacts.get("execution_reply"):
                        if meta.get("primary_mode") == "direct_execution" and meta.get("matched_capabilities") and not artifacts.get("tools_used"):
                            task_store.update_step(run_id, step["index"], "failed", "Verification failed: no matching tool was actually invoked.")
                            return {"status": "failed", "run_id": run_id, "error": "Execution narrated without invoking any matched tool.", "plan": task_store.get(run_id)}
                        task_store.update_step(run_id, step["index"], "completed", "Execution output verified.")
                        continue

                    max_retries = max(0, int(budget.get("max_retries") or 2))
                    prompt_to_run = f"{original_request}{prior_notes}".strip()
                    reply = ""
                    trace: list[dict[str, Any]] = []
                    for attempt_idx in range(max_retries + 1):
                        reply = self.brain.ask(
                            prompt_to_run,
                            ledger=ledger,
                            on_step_checkpoint=_checkpoint_ledger,
                        )
                        trace = getattr(self.brain, "last_execution_trace", []) or []
                        _checkpoint_ledger(ledger)

                        # Guard against text-only narration when executable matched/activated tools were expected
                        expected_tools = activated_caps or (
                            meta.get("matched_capabilities")
                            if meta.get("primary_mode") in {"direct_execution", "multi_tool_execution"}
                            else []
                        )
                        successful_calls = [t for t in trace if t.get("status") == "success"]
                        if expected_tools and not successful_calls and attempt_idx < max_retries:
                            recoveries.append(
                                {
                                    "attempt": attempt_idx + 1,
                                    "tool": str(expected_tools[0]),
                                    "category": "missing_tool_invocation",
                                    "error": "Model returned text without calling expected active tool.",
                                    "strategy": "Re-prompted model to invoke registered capability directly.",
                                }
                            )
                            prompt_to_run = (
                                f"{original_request}{prior_notes}\n"
                                f"[ACTION REQUIRED: You did not invoke any tool call. Call registered tool(s) "
                                f"{', '.join(str(x) for x in expected_tools[:4])} directly now and return the real tool output.]"
                            ).strip()
                            continue

                        # Detect unrecovered tool failure from this execution attempt
                        unrecovered: dict[str, Any] | None = None
                        for t_idx in range(len(trace) - 1, -1, -1):
                            entry = trace[t_idx]
                            if entry.get("status") in {"error", "unavailable"}:
                                later_ok = any(l.get("status") == "success" for l in trace[t_idx + 1 :])
                                if not later_ok:
                                    unrecovered = entry
                                break

                        if unrecovered is None or attempt_idx >= max_retries:
                            break

                        classified = classify_tool_error(
                            str(unrecovered.get("tool") or ""),
                            dict(unrecovered.get("args") or {}),
                            str(unrecovered.get("error") or ""),
                            unrecovered.get("output"),
                        )
                        recoveries.append(
                            {
                                "attempt": attempt_idx + 1,
                                "tool": str(unrecovered.get("tool") or ""),
                                "category": classified["category"],
                                "error": str(unrecovered.get("error") or "")[:240],
                                "strategy": classified["recovery_strategy"],
                            }
                        )
                        if not classified.get("retry_recommended"):
                            break

                        if classified["category"] == "missing_dependency" and classified.get("target_package"):
                            from tools.self_engineer import install_approved_dependency

                            dep_res = install_approved_dependency(
                                str(classified["target_package"]),
                                purpose=f"Required by {unrecovered.get('tool')}",
                            )
                            if dep_res.get("status") == "installed":
                                prompt_to_run = (
                                    f"{original_request}{prior_notes}\n"
                                    f"[RECOVERY: Installed missing package '{classified['target_package']}'. Retry cleanly.]"
                                ).strip()
                                continue
                            break

                        if classified["category"] in {"broken_implementation", "missing_capability"}:
                            repo_root = get_source_repo_dir()
                            if repo_root and (repo_root / ".git").exists():
                                repair_req = (
                                    f"Repair or implement '{unrecovered.get('tool')}' for: {original_request}. "
                                    f"Error observed: {unrecovered.get('error')}"
                                )
                                target_mods = [classified["target_module"]] if classified.get("target_module") else None
                                eng_fix = run_autonomous_engineering(
                                    repair_req,
                                    target_files=target_mods,
                                    verify_full_suite=False,
                                    safety_gate=gate,
                                )
                                if eng_fix.get("status") == "validated":
                                    prom_fix = integrate_and_activate_candidate(
                                        str(eng_fix.get("change_id") or ""),
                                        verify_regression=True,
                                        original_request=original_request,
                                        safety_gate=gate,
                                    )
                                    artifacts["integration"] = prom_fix
                                    if prom_fix.get("status") == "promoted" and prom_fix.get("integration_state") == "activated":
                                        meta["dev_run_id"] = eng_fix.get("run_id", "")
                                        meta["change_id"] = eng_fix.get("change_id", "")
                                        prompt_to_run = (
                                            f"{original_request}\n"
                                            f"[RECOVERY ACTIVATED: Candidate {meta['change_id']} fixed '{unrecovered.get('tool')}'. "
                                            f"Re-execute cleanly now.]"
                                        )
                                        continue
                            break

                        if classified["category"] == "invalid_arguments":
                            prompt_to_run = (
                                f"{original_request}{prior_notes}\n"
                                f"[RECOVERY HINT: {classified['recovery_strategy']}]"
                            ).strip()
                            continue
                        break

                    artifacts["execution_reply"] = reply
                    artifacts["tools_used"] = [t.get("tool") for t in trace if t.get("status") == "success"]
                    artifacts.setdefault("step_results", {})[str(step["index"])] = str(reply)[:500]
                    _checkpoint_ledger(ledger)
                    low_rep = str(reply or "").lower()
                    if any(err_m in low_rep for err_m in ("i couldn't reach gemini", "rate limited", "i hit an error")):
                        task_store.update_step(run_id, step["index"], "paused" if "rate limit" in low_rep else "failed", str(reply)[:400])
                        task_store.checkpoint(run_id, status="interrupted", metadata_updates={"ledger_state": ledger.export_state(), "artifacts": artifacts, "recoveries": recoveries})
                        return {"status": "interrupted", "run_id": run_id, "reply": reply, "plan": task_store.get(run_id)}
                    task_store.update_step(run_id, step["index"], "completed", str(reply)[:400])

                elif kind == "record":
                    rep_str = str(artifacts.get("execution_reply") or "").lower()
                    has_verified_exec = bool(artifacts.get("execution_reply")) and not any(
                        m in rep_str for m in ("i couldn't reach gemini", "rate limited", "i hit an error", "could not complete")
                    )
                    rec_out = record_verified_outcome(
                        original_request,
                        decision={"primary_mode": meta.get("primary_mode"), "context_snapshot": {}},
                        verified=has_verified_exec,
                        output_summary=str(artifacts.get("execution_reply") or artifacts.get("integration") or "Completed"),
                        tools_used=artifacts.get("tools_used") or [],
                        recoveries=recoveries,
                        dev_run_id=str(meta.get("dev_run_id") or ""),
                        memory=self.memory,
                    )
                    artifacts["recorded"] = rec_out
                    task_store.update_step(run_id, step["index"], "completed", str(rec_out.get("discovery_key") or "Verified outcome saved."))

            except (TimeoutError, InterruptedError, ConnectionError, OSError) as exc:
                task_store.update_step(run_id, step["index"], "in_progress", f"Interrupted: {exc}")
                task_store.checkpoint(
                    run_id,
                    status="interrupted",
                    summary=f"Interrupted at step {step['index']}: {exc}",
                    metadata_updates={"ledger_state": ledger.export_state(), "artifacts": artifacts},
                )
                return {
                    "status": "interrupted",
                    "run_id": run_id,
                    "interrupted_step": step["index"],
                    "error": str(exc),
                    "plan": task_store.get(run_id),
                }
            except Exception as exc:
                classified = classify_tool_error("orchestrator", {}, str(exc))
                task_store.update_step(run_id, step["index"], "failed", f"{classified['category']}: {exc}")
                task_store.checkpoint(
                    run_id,
                    status="paused",
                    metadata_updates={"ledger_state": ledger.export_state(), "artifacts": artifacts},
                )
                return {
                    "status": "failed",
                    "run_id": run_id,
                    "error_classification": classified,
                    "error": str(exc),
                    "plan": task_store.get(run_id),
                }

        final_summary = str(artifacts.get("execution_reply") or f"Completed {len(steps)} step(s).")
        finished = task_store.finish(run_id, True, final_summary[:1800])
        set_progress("Completed.", active=False)
        return {
            "status": "completed",
            "run_id": run_id,
            "primary_mode": meta.get("primary_mode"),
            "reply": final_summary,
            "artifacts": artifacts,
            "ledger_entries": len(ledger.entries),
            "plan": finished,
        }


def mock_or_real_gate(gate: Any) -> Any:
    """Enter SafetyGate.task_scope() when provided, else a no-op context."""
    fn = getattr(gate, "task_scope", None)
    return fn() if callable(fn) else nullcontext()
