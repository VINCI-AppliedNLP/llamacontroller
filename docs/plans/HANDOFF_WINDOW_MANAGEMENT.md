# Handoff: enable/disable, delete, and cancel-active for scheduled windows

## Task

Fix this gap found during browser testing: "Windows can't be edited to enabled or
disabled, or deleted, and an active one can't be cancelled from the UI."

Admins need, on `/windows` and through `/api/v1/windows`:

1. Enable / disable a window.
2. Delete a window.
3. Cancel an active window.

Editing a window's name, times or recurrence is out of scope.

## Start here

- **Work in the existing checkout**
  (`C:\Users\VHASLCShiJ\Projects\OpencodeProjects\llamacontroller`). It holds a
  large set of uncommitted bug fixes and new mock/test files that this work
  builds on. A fresh worktree or clone would not have them. Do not revert them.
- `AGENTS.md` has the repo rules. Its statement that `tests/mock/` is absent is stale.
- Design doc: [SCHEDULED_MODEL_LIFECYCLE.md](./SCHEDULED_MODEL_LIFECYCLE.md).
  Update it with whatever behaviour you implement.

## What exists (all under `src/llamacontroller/`)

| Piece | State |
|---|---|
| `api/windows.py` | `PATCH /{id}` toggles `enabled` (pending only). `DELETE /{id}` means **cancel**, keeps the row (pending only). No hard delete. |
| `web/routes.py` | `GET /windows`, `POST /windows`, `DELETE /windows/{id}` (cancel). No toggle or delete route. `_window_display`, `_fetch_windows` shape the page data. |
| `web/templates/partials/window_list.html` | Only pending rows have a button (Cancel). A "disabled" badge already exists. |
| `db/crud.py` | `delete_window()` exists but no route calls it. |
| `core/scheduler.py` | `WindowScheduler.tick` loads `enabled=True` windows, then `_shutdown_step` / `_reload_step`. |
| `api/dependencies.py` | `get_window_scheduler()` returns the running instance (503 if not started). |

So enable/disable is mainly a UI gap; delete and cancel-active need backend work.

## Traps

1. **Never disable an active window.** `tick` only reads enabled windows, so its
   models would never be reloaded. Keep the toggle pending-only.
2. **Cancel-active races the scheduler.** `_shutdown_step` and `_reload_step`
   await model unloads/loads and then write `status`, `enabled` and the snapshot,
   which would overwrite a concurrent cancel. Share an `asyncio.Lock` between the
   tick and the cancel path, and after acquiring it `db.refresh()` the row and
   re-check `status`/`enabled` (the tick's window list is read earlier).
3. **Re-enabling can unload models immediately.** `find_due_occurrence` fires any
   occurrence whose start has passed, is after `created_at` and differs from
   `last_start_date`. This applies even if the window's end time has passed.
4. **Keep `DELETE /api/v1/windows/{id}` as cancel.** It is documented and tested.

## Proposed behaviour (not yet confirmed by the user; check first)

- **Enable/disable:** pending only. On re-enable, skip an occurrence whose start
  already passed (recurring: record its date in `last_start_date`). Refuse to
  re-enable a one-shot whose `start_at` has passed (409). Disabled rows show no
  "Next fire".
- **Delete:** a hard delete for pending, cancelled and expired windows; active
  returns 409. For the API use `DELETE /{id}?purge=true`, plus a matching web
  route. Add `hx-confirm` and a `window_delete` audit entry.
- **Cancel active:** reload the snapshot immediately (skipping running instances),
  then set `cancelled`, `enabled=False` and clear the snapshot. If a load fails,
  stay cancelled, keep `last_error` and report it (the Cancelled section does not
  show it yet). Loads can be slow, so disable the button and show a spinner.
- **Overlapping active windows:** if another window is still active, do not
  reload; move the snapshot to that window so the models return when it ends.

## Tests and verification

Add focused cases to `tests/unit/test_windows_api.py`,
`tests/unit/test_windows_web.py` and `tests/unit/test_scheduler_sweeps.py`:
toggle and re-enable after the start time, delete by status, non-admin 403,
cancel-active reload, load failure, and cancel during a sweep.

```powershell
$py = "C:\Users\VHASLCShiJ\software\miniforge3\envs\opencode\python.exe"
$env:PYTHONPATH = "src"
& $py -m pytest -q --no-cov
```

`ruff`, `black` and `mypy` were not installed in this env.

For a browser check, never run against the repo's `config/` or `data/`. A sandbox
with mock GPUs may still exist at
`C:\Users\VHASLCShiJ\.copilot\session-state\3235f46d-dff9-44e1-89e7-7bf958079ae7\files\sandbox`
(`start.ps1` serves `http://127.0.0.1:3000` without reload; restart it after
Python edits; test accounts are in its `config\auth-config.yaml`). The user runs
Edge with CDP on `localhost:9222`.

Mock defaults: each GPU has 49152 MiB and each fake model holds 22528 MiB
(see `tests/mock/README.md`).
