# 6. Web UI Guide

LlamaController provides a user-friendly Web UI for managing models, GPUs, tokens, and viewing system status.

## Logging In

- Access the Web UI at `http://localhost:3000`
- Enter your username and password to log in

## Dashboard Overview

- View loaded models and their status
- See GPU assignments, port numbers, and memory usage
- Load, unload, or switch models directly from the dashboard
- See the [next scheduled shutdown](#dashboard) and its countdown
- See which processes (PID, name, memory, owning user) are using each GPU, including processes started by other users when the [GPU process helper](gpu-status-detection.md#gpu-process-helper-least-privilege) is configured

## Loading Models

- Select a model from the dropdown list
- Choose one or more GPUs using toggle buttons or checkboxes
- Click "Load Model" to start the model on selected GPU(s)

## GPU Selection Controls

- Toggle buttons or checkboxes allow flexible GPU selection
- Selected GPUs are displayed before loading
- Only available GPUs can be selected

## API Token Management

- Navigate to the "Tokens" page to create, view, or revoke API tokens
- Use tokens for authenticating API requests

## Scheduled Shutdown Windows

A scheduled shutdown unloads all models during a time slot and reloads them afterwards (for example, to free GPUs overnight). All logged-in users can see upcoming shutdowns; only **root** can configure them.

### Who sees what

| | Root | Everyone else (including admins) |
|---|---|---|
| Dashboard | Next shutdown, plus the two after it | Next shutdown |
| "Schedules" page (`/windows`) | All schedules and their details, with all controls | Read-only list of live schedules |
| Shutdown API (`/api/v1/windows`) | Yes | No (403) |

*Live schedules* are the enabled ones that will fire again, plus any shutdown in progress. The read-only page does not show disabled, cancelled or expired schedules, error details or history. It does not refresh by itself, so reload it to see changes.

### Dashboard

- The **Next Scheduled Shutdown** card shows the schedule's name, recurrence, start time (server time) and a countdown. It shows "No shutdown scheduled" if there is none.
- During a shutdown, a banner shows when it ends and counts down until loading is re-enabled. The Load buttons are disabled.
- The page checks for changes every 5 seconds, so new, disabled or cancelled schedules appear without a reload.

### Managing schedules (root only)

The rest of this section describes the root view of the "Schedules" page.

- **Schedule Shutdown Period**: choose a recurrence and times (server local time).
  - *One-shot*: absolute start and end; start must be in the future and within 30 days.
  - *Daily*: `HH:MM` start and end (end earlier than start means it ends the next day).
  - *Weekly*: same, plus a weekday.
  - Start and end must differ; an identical pending/active window is rejected as a duplicate.
- **At start**: every currently loaded model is unloaded, and its model and GPU are remembered.
- **At end**: exactly those models are reloaded on their original GPUs (models already running are skipped). The scheduler checks every 5 seconds, so actions happen within a few seconds of the set time.
- **Statuses**: `pending` (waiting), `active` (models are shut down), `expired` (finished one-shot), `cancelled`. Recurring windows return to `pending` after each reload.
- **While active**: loading and switching models is refused for all users, root included (API returns 409). Unloading still works.
- **Cancel / enable / disable / delete**: *pending* windows can be cancelled (kept in history as `cancelled`) or enabled/disabled (`PATCH /api/v1/windows/{id}`). Cancelling an `active` window reloads its models immediately and allows loading again (if no other window is active). Pending, cancelled and expired windows can be deleted.
- **Failures**: if an unload or reload fails, the error is shown on the window. A recurring window that fails 3 occurrences in a row is cancelled automatically; a one-shot window still expires.
- The server must be running at the end time for models to be reloaded.
- API: see [Shutdown Window API](user-manual-04-api.md#shutdown-window-api-root-only). All actions are recorded in the audit log.

## Viewing Logs

- Access the "Logs" page to view recent system and model logs
- Useful for troubleshooting and monitoring

## Accessing API Documentation

- Authenticated users can access the llama.cpp API UI (Swagger) via the navigation link
- Interactive API testing is available through the integrated documentation

## Troubleshooting via Web UI

- Error messages and status indicators are shown in the dashboard
- Use logs and model status to diagnose issues

---
