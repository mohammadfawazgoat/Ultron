# Ultron self-development safety model

Ultron's self-development tools support source inspection and a gated candidate lifecycle. They do not patch the running checkout directly.

## Candidate lifecycle

1. `inspect_own_architecture` and `search_own_code` build a static AST/source index. They do not import project modules.
2. `self_modify_feature` asks Gemini for a small backend-only plan and creates a named Git branch plus worktree under `%APPDATA%\Ultron\selfdev\worktrees`.
3. Candidate patches are constrained to top-level Python modules under `core/`, `tools/`, and `voice/`. The QML/HUD, themes, shaders, build files, dependency manifest, entry point, safety controls, and high-impact computer-control modules are not self-editable.
4. Validation parses candidate code and runs `compileall`. It does not import generated modules or automatically execute them. New tool modules have stricter import, module-load, and operation checks.
5. A candidate is checkpointed on its local self-development branch. The assistant returns its ID and instructions to inspect the diff.
6. Running candidate tests requires separate approval. Tests execute as the current Windows user; a Git worktree is file isolation, **not an OS security sandbox**.
7. Promotion requires a separate explicit request and SafetyGate confirmation with the diff. It is local-only; Ultron does not push to GitHub or rebuild automatically.
8. Promoted changes can be rolled back through a separately confirmed Git revert. Candidate branches/worktrees can be discarded through a separately confirmed action.
9. Rebuilding the executable is an independent confirmed action. The rebuild script creates a unique staging build, smoke-tests it, preserves the previous app directory as a rollback copy, and only then swaps the new build into place.

## Safety boundaries

- High-risk actions and self-development lifecycle operations remain confirmation-gated even when general Safe Mode is disabled.
- Self-development cannot change the safety gate, source path logic, self-development engine, coding providers, dependency installer, improvement scheduler, development history, code runner, application entry point, dependency manifest, rebuild script, or existing high-impact file/app/system control modules.
- Generated code cannot directly import process, network, native, filesystem, UI-input, or registry modules into a new tool. It cannot call dynamic `eval`/`exec`/imports or alter SafetyGate callbacks/mode.
- Dependencies are not automatically installed. Dependency changes require a separate reviewed workflow.
- The current system does not provide Windows Sandbox/AppContainer isolation. Static checks and branch isolation reduce risk but are not a substitute for OS-level containment; any approved test code still runs with the user's account permissions.
- UI is frozen: no autonomous or manual self-development changes are allowed to QML, themes, shaders, layout, or visual components.

## Task planning and research

Multi-turn plans are stored in the existing SQLite preferences store under `%APPDATA%\\Ultron`. Ultron can create an ordered plan, record per-step outcomes, pause on blockers, and retrieve it after restart. Public technical research uses a bounded DuckDuckGo search request; the query leaves the machine, and returned snippets are untrusted data. Do not send private content or credentials in a search query.

Newly promoted Python tools in the external source checkout are re-discovered on the next assistant request, without restarting the running desktop process. Changes to protected/core runtime files still require a separately approved rebuild.

## Internal agents, dependencies, and improvement scanning

`run_internal_agents(goal, roles, context)` runs a sequential advisory pipeline over the configured coding provider. Supported roles are `planner`, `researcher`, `coder`, and `reviewer` (maximum four). Output is untrusted advisory text: it cannot execute code, edit files, or promote changes. The operator still stages any implementation through the isolated self-development workflow.

`install_approved_dependency(package, version="")` installs one plain PyPI distribution into the checkout's `.venv` only after a mandatory SafetyGate confirmation. It accepts a strict package name and optional exact version, never edits `requirements.txt`, refuses when no local virtualenv exists, and returns the tail of the pip output. It cannot install from URLs, flags, or shell fragments.

`scan_backend_improvements(focus="")` performs a static, read-only scan of `core/`, `tools/`, `voice/`, and `tests/` for TODO/FIXME markers, public tool functions without docstrings, tool modules without a matching test file, and oversized modules. Results persist under `%APPDATA%\Ultron` and are also appended to the local development history. `start_improvement_scheduler(interval_hours)` and `stop_improvement_scheduler()` control an opt-in daemon that reruns this local scan while Ultron is running; it is disabled by default, never calls a model, and never touches the source tree.

`read_development_history(limit)` returns the append-only local log of candidate validation, test runs, promotions, denials, rollbacks, discards, dependency installs, and scans. The log lives under `%APPDATA%\Ultron\data`, so recording events never dirties the Git checkout or blocks later promotions.

## Commands exposed to the assistant

- `inspect_own_architecture(query)` — static backend module/import/symbol overview.
- `search_own_code(query)` — literal backend source search.
- `self_modify_feature(request)` — stage, statically validate, and checkpoint a backend candidate.
- `inspect_self_change_diff(change_id)` — view candidate metadata and diff.
- `validate_self_change(change_id, run_tests=False)` — static checks; tests require separate approval.
- `promote_self_change(change_id)` — explicitly promote after mandatory SafetyGate confirmation.
- `rollback_self_change(change_id)` — create a confirmed Git revert.
- `discard_self_change(change_id)` — remove an unpromoted candidate after confirmation.
- `rebuild_and_restart_self(restart_after=False)` — start the staged rebuild after a separate confirmation.
- `run_internal_agents(goal, roles, context)` — bounded advisory planner/coder/reviewer pipeline.
- `install_approved_dependency(package, version)` — confirmed single-package install into `.venv`.
- `scan_backend_improvements(focus)` / `get_latest_improvement_scan()` — static maintenance findings.
- `start_improvement_scheduler(interval_hours)` / `stop_improvement_scheduler()` — opt-in local scans.
- `read_development_history(limit)` — local append-only development log.
- `list_capabilities(query)` / `get_capability_details(capability_id)` — persistent capability metadata.
