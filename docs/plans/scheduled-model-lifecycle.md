# Scheduled Model Shutdown — Time-Window Design

**Status:** Implemented and verified on Python 3.12 (updated 2026-12-29) — see [Section 12](#12-implementation-status-2026-12-29) for results and remaining limitations.
**Scope:** Add time-window based scheduled model shutdown and reload of *all* models on the GPUs, with persistence, an in-process scheduler, REST API, and a web UI.

**Locked-in decisions (2026-12-16):**
- **Concept: a time window.** The user configures `start_time` / `end_time` (+ recurrence `none` / `daily` / `weekly`). At `start_time` → unload **all currently loaded models** (across all GPUs). At `end_time` → load back the models that were shut down, on their original GPU(s).
- **Scope: all models.** At shutdown, snapshot every loaded instance `(gpu_id, model_id)`. At reload, load exactly that snapshot — never models that were never loaded.
- **Reload semantics: the models come back.** At window end, each snapshotted instance is loaded back on its original GPU(s). If it happens to be running already (e.g. manually restarted), it is skipped.
- **One-shot and recurring windows** (`none` / `daily` / `weekly`).
- **Catch-up**: on startup, a window occurrence whose start time has passed is executed immediately.
- **Time storage**: naive local time (consistent with the codebase), displayed as-is. One-shot windows store an absolute `start_at`; recurring windows store `start_time`/`end_time` (HH:MM) + optional `weekday` (for weekly).
- **Permissions**: root-only management — all window endpoints and every change through the UI require the root user. All logged-in users can view live schedules (§7).
- **Failure policy**: per-occurrence failure counter; after **3 consecutive failed occurrences**, a recurring window is marked `cancelled` (terminal) and the operator is alerted in the UI. One-shot windows expire after their occurrence (no auto-cancel needed).
- **Snapshot persistence**: the snapshot (JSON list of instances) is stored on the window row, so it survives application restarts.

## 1. Goals

Enable the root user to configure time windows in which all models are shut down, and which automatically bring those models back when the window ends — e.g. "from 18:00 to 09:00 tomorrow the models stay off", recurring daily/weekly, or one-shot.

## 2. Non-goals (MVP)

- Per-model or per-GPU windows (the scope is all models at once).
- Cross-process scheduling via cron/Windows Task Scheduler.
- Changing the GPU memory/load admission logic.
- Automatic retry loops beyond re-arming recurring windows (retry = let it fire again).

## 3. Terminology & semantics

| Term | Meaning |
|---|---|
| **Window** | A time slot: `start_time` (HH:MM) / `end_time` (HH:MM) + `recurrence` (`none` / `daily` / `weekly`) + optional `weekday` (0=Mon..6=Sun, for weekly) + `enabled` flag. Optional user `name`. One-shot windows store an absolute `start_at` instead of `start_time`/`end_time`. |
| **Occurrence** | One firing of a window. For daily: the occurrence starting today/tomorrow at `start_time`. For weekly: the occurrence starting next on `weekday`. For one-shot: the single absolute occurrence. |
| **Snapshot** | JSON list of successfully-unloaded instances `{gpu_id, model_id}` captured at the shutdown step. Persisted on the window row; cleared after the reload step. |
| **States** | `pending` (waiting for an occurrence) → `active` (shutdown done, waiting for reload) → back to `pending` (reload done). One-shot: final state `expired`. Terminal: `cancelled` (user-cancel or 3-consecutive-failure lockout) and `expired`. |

Window behavior:
- **Shutdown sweep** (at occurrence start): for every instance in `lifecycle.gpu_instances` → `unload_model(instance_key)`. Successfully unloaded instances are recorded into the snapshot. Models that fail to unload are NOT in the snapshot (at reload, they're already running; nothing to do).
- **Reload sweep** (at occurrence end): for each instance in the snapshot → `load_model(model_id, gpu_id)`. If the model is already running on that GPU → skip. (Because the snapshot may be stale — e.g. the app missed the end time — any instance with an error is recorded; remaining instances continue to be attempted.)
- **Recurrence**: after the reload sweep completes, the occurrence advances. Next occurrence's start/end times are computed fresh each tick (daily: today/tomorrow at the same time; weekly: next matching weekday at the same time). `last_start_date` (the date of the last shutdown occurrence) deduplicates double-fires.
- **Failure handling**: an occurrence is counted as failed if the shutdown sweep raised at least one exception, OR the reload sweep raised at least one exception (for that occurrence). Consecutive failed occurrences across the window's history are tracked in `consecutive_failures`; at 3, the window is marked `cancelled` and hidden from the upcoming widget.
- **Cleanup**: after the reload sweep completes, the snapshot is cleared. One-shot window → marked `expired` (terminal) and disabled.

Validation: at creation, `end_time != start_time`; `start_time`/`end_time` are valid HH:MM; for weekly, `weekday` is required (0..6); for one-shot, `start_at` is required and must be strictly in the future (within ≤ 30 days); the window must not have an identical pending/active twin (same name + same start/end + same recurrence) — 409.

## 4. Architecture

### 4.1 New components

```
core/scheduler.py      # WindowScheduler: asyncio background loop + occurrence evaluation + sweeps
models/schedule.py     # Pydantic request/response models for windows
api/windows.py         # /api/v1/windows REST endpoints
web/templates/windows.html
web/templates/partials/window_list.html
```

### 4.2 New database table

`shutdown_windows` (see Section 5) — created via the existing `init_db()` / `Base.metadata.create_all`.

### 4.3 Scheduler engine

- **Implementation: in-process asyncio**, using the application's existing event loop (no APScheduler). Forces the air-gap offline deployment to keep working and matches the app's existing `asyncio` + lifespan style.
- `WindowScheduler` (new, `core/scheduler.py`):
  - Owns a background task `run()` started in the FastAPI lifespan.
  - Loop: load enabled windows from DB; for each, compute the next occurrence start/end; evaluate whether the shutdown step should fire now (start <= now and occurrence not yet fired) or the reload step should fire now (snapshot exists and end <= now); execute due steps **sequentially**.
  - Constructor accepts an injectable `clock` (default `datetime.now`) and `poll_interval` (default 5s) — see Section 9.2; this is internal and changes no runtime behavior.
  - Worst-case tick interval: 5s (default; `poll_interval` in tests).
  - Every step is wrapped in error capture; failures are recorded (and the window's consecutive failure count increments) but the loop keeps running.
- Restart behavior: on startup, pending and active windows are read from the DB. A window whose occurrence start time passed while the app was down fires immediately (catch-up, locked-in decision). A window active with a snapshot whose end time passed fires the reload immediately as well.

### 4.4 Lifecycle wiring

- `api/dependencies.py`: new global `_window_scheduler` + `get_window_scheduler()`.
- `main.py` lifespan:
  - Start: `WindowScheduler(...)` → `asyncio.create_task(scheduler.run())`; stored in `dependencies`.
  - Shutdown: cancel the background task and await it.
- Both sweeps call the existing public `ModelLifecycleManager` API:
  - shutdown → `await lifecycle.unload_model(instance_key)` for each loaded instance
  - reload → `await lifecycle.load_model(model_id, gpu_id)` for each snapshotted instance
- All state changes are audited via the existing `audit_logs` table (`window_create`, `window_cancel`, `window_shutdown`, `window_reload`, `window_failed`, `window_expired`).

## 5. Data model

```sql
CREATE TABLE shutdown_windows (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NULL,                                 -- optional user label
    recurrence VARCHAR(16) NOT NULL DEFAULT 'none', -- 'none' | 'daily' | 'weekly'
    weekday INTEGER NULL,                           -- 0=Mon..6=Sun, required for weekly
    start_time TEXT NULL,                           -- 'HH:MM' for recurring
    end_time TEXT NULL,                             -- 'HH:MM' for recurring
    start_at DATETIME NULL,                         -- absolute for one-shot
    end_at DATETIME NULL,                           -- absolute for one-shot (computed at creation)
    enabled BOOLEAN NOT NULL DEFAULT TRUE,
    status VARCHAR(16) NOT NULL DEFAULT 'pending',  -- pending | active | cancelled | expired
    last_start_date DATE NULL,                      -- date of last shutdown occurrence (dedupe)
    active_snapshot TEXT NULL,                      -- JSON list [{gpu_id, model_id}]
    consecutive_failures INTEGER NOT NULL DEFAULT 0,
    last_error TEXT NULL,
    created_at DATETIME NOT NULL,
    created_by VARCHAR(50) NULL
);
CREATE INDEX ix_shutdown_windows_status ON shutdown_windows(status);
```

Notes:
- For one-shot windows, `start_at` is stored as an absolute datetime; `start_time`/`end_time` are NULL and the occurrence advances to nothing (window expires after firing).
- For recurring windows, `start_time`/`end_time` (HH:MM) are the source of truth; the occurrence's start/end datetimes are computed fresh each tick.
- `end_at` for recurring windows is computed; for one-shot, `end_at` is computed at creation time from `start_at` + the window duration? **No** — for one-shot, both `start_at` and `end_at` are provided by the user (datetime-local input or API `end_at`). Validation: `end_at > start_at`.
- The snapshot is only ever written/cleared by the scheduler — the user can't edit it.

## 6. REST API — `/api/v1/windows` (tag `windows`, root-only)

All endpoints require the `require_root` dependency (else 403).

| Method | Path | Request | Response |
|---|---|---|---|
| `GET` | `/api/v1/windows` | `?status=pending&enabled=true&limit=100` (optional) | `{ windows: [WindowOut, ...] }` |
| `POST` | `/api/v1/windows` | `CreateWindowRequest` | `WindowOut` (201) |
| `GET` | `/api/v1/windows/{id}` | — | `WindowOut` |
| `DELETE` | `/api/v1/windows/{id}` | `?purge=true` (optional) | `{ success, message }` (cancel pending/active; `purge` hard-deletes non-active) |
| `PATCH` | `/api/v1/windows/{id}` | `{ enabled: bool }` | `WindowOut` (pending only; see §8.1) |

`CreateWindowRequest`: `{ name?, recurrence, weekday?, start_time?, end_time?, start_at?, end_at? }`.
- One-shot (`recurrence=none`): require `start_at` and `end_at` (strictly future, `end_at > start_at`, within ≤ 30 days); `weekday`/`start_time`/`end_time` MUST be absent.
- Recurring (`daily`/`weekly`): require `start_time` and `end_time` (valid HH:MM, distinct); `weekday` required for `weekly`; `start_at`/`end_at` MUST be absent.
- Response `WindowOut`: `{ id, name, recurrence, weekday, start_time, end_time, start_at, end_at, enabled, status, last_start_date, active_snapshot (list of {gpu_id, model_id}), snapshot_count, consecutive_failures, last_error, created_at, created_by }`.

Errors: 400 validation, 403 non-root, 404 unknown id, 409 duplicate, 422 malformed body.

## 7. Web UI

New `/windows` page (Jinja2 + HTMX), linked from the dashboard navbar. Non-root users get a read-only list of live schedules (`windows_readonly.html`); for root the page is a **time-slot configuration surface**:

- Header: "Schedules" with counts (pending/active/cancelled/expired).
- Create form (HTMX POST): name (optional), recurrence (`one-shot` / `daily` / `weekly`), one-shot → datetime-local start + end; recurring → time pickers start/end + weekday selector (weekly). Live validation feedback (end != start; recurring end must not equal start; one-shot end > start).
- List (HTMX): pending / active / cancelled / expired sections, each row showing name, recurrence (+ weekday), start→end, state badge, next-fire countdown, `active_snapshot` count, `consecutive_failures`, `last_error`; per-row **Cancel** button (HTMX DELETE); pending rows also have **Enable/Disable** and **Delete**, active rows **Cancel now** (confirm + spinner), cancelled/expired rows **Delete**.
- Dashboard: "Next Scheduled Shutdown" card with a countdown for all users (root also sees the two that follow), linking to `/windows`.

Templates: `windows.html` (page) + `partials/window_list.html` (list + form) + `windows_readonly.html` (non-root). Reuse the existing Tailwind/HTMX/Alpine stack and existing dashboard patterns.

## 8. Execution semantics & failure handling

Ticks are evaluated sequentially for all enabled windows; each step is a try/except:

1. **Shutdown step** (occurrence start <= now, not yet fired this occurrence):
   - Wait for in-progress loads (`lifecycle.loading_keys`) to finish, so they are swept too. New loads are refused while the window is active (§8.2).
   - Snapshot = `{}`; for each instance in `lifecycle.gpu_instances` (all GPUs):
     - `unload_model(instance_key)`; on success → record `{gpu_id, model_id}` in snapshot; on failure → record error, continue.
   - Persist `active_snapshot`, set `last_start_date` = occurrence start date, `status = active`.
   - Record audit `window_shutdown`.
2. **Reload step** (snapshot exists and occurrence end <= now):
   - For each `{gpu_id, model_id}` in snapshot: `load_model(model_id, gpu_id)`; on success → audit `window_reload`; on failure → record error, continue.
   - Clear `active_snapshot`; advance occurrence; `status = pending` (one-shot → `expired`, `enabled = false`).
   - Record audit `window_reload`.
3. **Occurrence accounting**: an occurrence is "failed" if the shutdown or reload step raised at least one exception for it; `consecutive_failures` increments on failure and resets on success. At 3 → window marked `cancelled` (terminal) — operator alerted in the UI.
4. **Cancel**: see §8.1.

### 8.1 Window management (enable/disable, delete, cancel)

- **Enable/disable** (`PATCH /{id}`, web `POST /windows/{id}/toggle`): pending windows only — never an active one, since `tick` reads only enabled windows and its models would never reload. On re-enable, an occurrence whose start already passed is skipped (recurring: its date is stored in `last_start_date`); a one-shot whose `start_at` has passed returns 409. Disabled rows show no "Next fire".
- **Cancel** (`DELETE /{id}`, web `DELETE /windows/{id}`): pending → `cancelled`, kept for history. Active → `WindowScheduler.cancel_active`: reloads the snapshot (skipping running instances), then sets `cancelled`, `enabled=false`, clears the snapshot. A load failure does not block the cancel; it is kept in `last_error` and reported (API `success=false` + message; web error banner; Cancelled list). If another window is still active, the snapshot is merged into that window instead so the models return when it ends.
- **Delete** (`DELETE /{id}?purge=true`, web `DELETE /windows/{id}/purge`): hard delete of pending, cancelled and expired windows; active → 409. Audited as `window_delete`; the UI asks for confirmation.
- **Concurrency**: `tick` and `cancel_active` share an `asyncio.Lock`. `tick` re-reads (`db.refresh`) each window and re-checks `status`/`enabled` before evaluating, so a toggle/cancel made mid-sweep is honoured.
- Editing name/times/recurrence is out of scope. Audit actions also include `window_enable` / `window_disable` (web).

### 8.2 Load blocking while a window is active

- From the moment a window is `active` until its reload step finishes, user-initiated load/switch is refused for everyone, admins included: management API `POST /api/v1/models/load` and `/switch` return 409, the dashboard routes show the same message. Unload stays allowed. The scheduler's own reload and cancel-active call the lifecycle manager directly and are not blocked. To override, cancel the active window.
- The dashboard shows a banner (window name, start → end in server time, countdown; "Restoring models…" after the end) and disables the GPU and Load buttons. It polls `GET /dashboard/blackout` every 5 s and reloads its content when the state changes. Overlapping windows are merged (earliest start, latest end).

Notes:
- Catch-up: on startup, windows whose occurrence start has passed fire immediately (snapshot from currently loaded models). Windows whose end has passed with an existing snapshot fire the reload immediately.
- Windows created while the app is down are created normally; they begin firing from the next tick.

## 9. Testing plan — thorough unit tests (primary gate)

The existing pytest setup is broken today (`pytest.ini` and `pyproject.toml` both point at `tests/`, which does not exist). The work fixes the test infrastructure and uses **real automated unit tests as the primary gate** — manual smoke scripts in `scripts/` remain only as an optional end-to-end sanity check.

### 9.1 Test infrastructure
- Create `tests/` with a single pytest source of truth (`pyproject.toml [tool.pytest.ini_options]`: `testpaths = ["tests"]`, `asyncio_mode = "auto"`, `branch = true` coverage with `term-missing`/`html`/`xml` reports). `pytest.ini` is removed (it currently wins and silently drops coverage).
- `pytest`, `pytest-asyncio`, `pytest-cov` are already in `[project.optional-dependencies] dev`.
- No GPU, no model files, no subprocess, no network: everything runs on fakes/mocks and in-memory SQLite.
- Test runner: the repo's `win_webdev` Python (see AGENTS.md), e.g. `pytest tests/ -v`.

### 9.2 Time injection (design requirement for the scheduler)
`WindowScheduler` takes an injectable `clock` (default `datetime.now`) and `poll_interval` (default 5s) so unit tests drive occurrence evaluation with a frozen/fake clock — no real sleeping. This is the one deliberate design-for-test change to `core/scheduler.py`; it is internal constructor injection and does not change runtime behavior.

### 9.3 Test layout
```
tests/
  conftest.py                       # in-memory SQLite engine/session fixtures, FakeLifecycleManager, TestClient factory + auth overrides, frozen-clock fixture
  unit/
    test_occurrences.py             # pure occurrence math: daily next-occurrence, weekly next-matching-weekday, one-shot boundary, catch-up (past start/end), mid-window state (started but not ended), already-fired-today guard (last_start_date dedupe)
    test_window_validation.py       # CreateWindowRequest validation: one-shot (future start/end, end > start, ≤ 30 days) vs recurring (HH:MM, differ, weekday required for weekly, not both shapes), duplicate-candidate helper
    test_window_crud.py             # create/get/list/update/delete/mark-active/expire against in-memory SQLite; snapshot JSON round-trip; timestamps set
    test_scheduler_sweeps.py        # shutdown sweep: snapshot capture (all loaded instances), partial failure (failed unload — excluded from snapshot), empty-GPU case; reload sweep: snapshot load on the right GPU(s), already-running skip, load failure — error recorded; occurrence accounting: success resets consecutive_failures, failure increments; recurring re-arm advances to next occurrence; one-shot expiry; 3 consecutive failures — cancelled; cancel clears snapshot
    test_windows_api.py             # TestClient: auth required (401), non-root 403, root CRUD happy path (201/200), validation 400/422, duplicate 409, unknown id 404, DELETE cancels and clears snapshot
    test_windows_web.py             # TestClient GET /windows: root full page, non-root read-only live schedules, configuration 403 for non-root, next-shutdown card for all users
  integration/
    test_scheduler_loop.py          # WindowScheduler.run() with FakeLifecycleManager + real in-memory DB + tiny poll interval + frozen clock: one-shot shutdown → active → reload → expired; daily window re-arms across occurrences; catch-up on startup executes a past-start window immediately; a sweep failure does not kill the loop
```

### 9.4 What is NOT tested automatically
- Real llama-server subprocess loading (requires GPU + model files) — remains a manual smoke check (`scripts/test_windows.py`), same as existing scripts.
- Subprocess/timing behavior **is** covered without a GPU by a fake llama-server (`tests/mock/llama-server.bat`, see Section 12) driven by `scripts/test_windows_mock_llama.py`.
- Visual/responsive UI polish — verified manually.

### 9.5 Gates
- `pytest tests/` must pass fully before the feature is called done.
- Coverage target: ≥ 80% line coverage (branch-aware) on the **new** modules (`core/scheduler.py`, `models/schedule.py`, `api/windows.py`, window CRUD in `db/crud.py`). Existing untested modules are not gated.
- Manual smoke script remains a final opt-in end-to-end check, not a gate.

## 10. File-by-file change list

**New:**
- `src/llamacontroller/core/scheduler.py` — `WindowScheduler`
- `src/llamacontroller/models/schedule.py` — `CreateWindowRequest`, `WindowOut`, `WindowListResponse`
- `src/llamacontroller/api/windows.py` — `/api/v1/windows` router
- `src/llamacontroller/web/templates/windows.html`
- `src/llamacontroller/web/templates/partials/window_list.html`
- `scripts/test_windows.py`
- `docs/plans/scheduled-model-lifecycle.md` (this document)
- `tests/` — `conftest.py`, `unit/test_occurrences.py`, `unit/test_window_validation.py`, `unit/test_window_crud.py`, `unit/test_scheduler_sweeps.py`, `unit/test_windows_api.py`, `unit/test_windows_web.py`, `integration/test_scheduler_loop.py` (see Section 9)

**Modified:**
- `src/llamacontroller/db/models.py` — add `ShutdownWindow`
- `src/llamacontroller/db/crud.py` — window CRUD (`create_window`, `get_window`, `list_windows`, `update_window`, `delete_window`, `update_window_state`)
- `src/llamacontroller/api/dependencies.py` — window scheduler global + getter
- `src/llamacontroller/main.py` — lifespan: start/stop scheduler; include router
- `src/llamacontroller/web/routes.py` — `/windows` GET/POST/DELETE routes
- `src/llamacontroller/web/templates/base.html` — nav link (all logged-in users)
- `src/llamacontroller/web/templates/partials/dashboard_content.html` — next-shutdown card (all users)
- `src/llamacontroller/web/templates/dashboard.html` — countdowns and change polling
- `src/llamacontroller/web/templates/windows_readonly.html` — non-root schedules view (new)
- `pytest.ini` — removed (single source of truth in `pyproject.toml`)
- `docs/user-manual-*.md` (optional) — user docs section

No new runtime dependencies. Test infrastructure changes: one-time consolidation of pytest config into `pyproject.toml` (pytest.ini removed; config files under `config/` are untouched). No changes to existing load/unload/lifecycle paths.

## 11. Risks & mitigations

| Risk | Mitigation |
|---|---|
| Reload failing after an unsuccessful load leaves the model down | `failed` + `last_error` visible in UI; window cancels after 3 consecutive failures; operator can re-create the window or load manually. |
| Shutdown sweep partially fails (some models unloaded, others not) | Snapshot records only successfully unloaded instances; at reload time only those are reloaded; remaining models stay running (safe). |
| Server clock drift / NTP changes | Naive local times documented; UI shows absolute local time. |
| Scheduler loop crash | Loop wrapped in try/except; `run()` restarts on exception (log + continue). |
| Restart with many windows | Catch-up executes due steps serially; logs make progress visible. |
| Deleting a window mid-sweep | Hard delete is refused for `active` windows (409); cancel-active shares a lock with the tick (§8.1). |
| Duplicate windows (same name) | 409 on identical name + recurrence + same times. |

## 12. Implementation status (2026-12-29)

### Done
- [x] All new source files in §10: `core/scheduler.py`, `models/schedule.py`, `api/windows.py`, `windows.html`, `partials/window_list.html`, `scripts/test_windows.py`.
- [x] All modified files in §10 (db models/crud, dependencies, `main.py` lifespan + router, web routes, nav link, dashboard widget).
- [x] Test files from §9.3 exist under `tests/unit/` and `tests/integration/`; `tests/conftest.py` updated.
- [x] Coverage gate on new modules met (run 2026-12-29): `scheduler.py` 85%, `api/windows.py` 86%, `models/schedule.py` 95% (88% combined, branch-aware).
- [x] `pytest tests/` passes (§9.5): 164 passed, 2 skipped (the skips need a real `llama-server` and use an outdated API).
- [x] `pytest.ini` deleted; `pyproject.toml` is the single source.
- [x] Window CRUD coverage in `db/crud.py`: 100%.
- [x] `scripts/test_windows.py` passes, run from a temp directory with test config. It now uses a throwaway process registry, so it no longer rewrites `data/processes.json`.
- [x] `/windows` and the dashboard widget checked in a browser against a throwaway app instance (create, recurrence switching, cancel).
- [x] Mock end-to-end scenarios for load failure, 3-consecutive-failure cancel, and cancel during a sweep.
- [x] User manual section in `docs/user-manual-06-web-ui.md`.
- [x] Post-review fixes: `created_at` uses local time; timezone-aware datetimes are rejected (422); a shutdown failure survives a restart (via `last_error`); a window is marked `active` before unloading, so it cannot be cancelled mid-sweep; header counts on `/windows` refresh after create/cancel.
- [x] **Fake llama-server** (beyond the original plan): `tests/mock/llama-server.bat` + `tests/mock/fake_llama_server.py`, same mechanism as the mock `nvidia-smi.bat`. Simulates load time (`MOCK_LLAMA_LOAD_SECONDS`, `/health` 503 → 200), slow unload (`MOCK_LLAMA_UNLOAD_SECONDS`, process and port linger after the controller stops it) and load failure (`MOCK_LLAMA_FAIL=1`).
- [x] **`scripts/test_windows_mock_llama.py`**: end-to-end smoke test in a temp dir (throwaway config/DB) using the real lifecycle manager, adapter, process registry and `WindowScheduler`. Verified: timed load, reload while the old process lingers, one-shot window shutdown → `active` → reload → `expired`, models back on original GPUs. PASSED.

### Update 2026-12-31: visibility for all users
- [x] Read-only `/windows` view for non-root users and next-shutdown card with countdown on the dashboard (§7).
- [x] Unit tests updated; `pytest tests/` passes (2 skipped).
- [x] Checked in Edge with separate root and regular-user sessions against a throwaway app instance and the fake llama-server, including a full shutdown/reload cycle and a phone-width view.

### Remaining limitations
- [ ] Verify against the `win_webdev` env (Python 3.14): it does not exist on the machine used; all results above are from the `opencode` env (Python 3.12).
- [ ] Not exercised with a real `llama-server` / real model load.
- The fake llama-server cannot model a slow `terminate()`: on Windows it kills the `.bat` wrapper instantly, so only the process/port lingers.
- By design: catch-up of a fully missed daily occurrence unloads and then immediately reloads at startup.
- Overlapping windows are not coordinated: one window's end can reload models during another's off period.
- Real load/unload calls block the event loop while a sweep runs.


