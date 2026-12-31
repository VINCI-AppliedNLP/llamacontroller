# 6. Web UI Guide

LlamaController provides a user-friendly Web UI for managing models, GPUs, tokens, and viewing system status.

## Logging In

- Access the Web UI at `http://localhost:3000`
- Enter your username and password to log in

## Dashboard Overview

- View loaded models and their status
- See GPU assignments, port numbers, and memory usage
- Load, unload, or switch models directly from the dashboard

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

Use the "Windows" page (`/windows`, admin only) to unload all models automatically during a time slot and reload them afterwards (for example, to free GPUs overnight). The dashboard also lists the next pending windows.

- **Create Window**: choose a recurrence and times (server local time).
  - *One-shot*: absolute start and end; start must be in the future and within 30 days.
  - *Daily*: `HH:MM` start and end (end earlier than start means it ends the next day).
  - *Weekly*: same, plus a weekday.
  - Start and end must differ; an identical pending/active window is rejected as a duplicate.
- **At start**: every currently loaded model is unloaded, and its model and GPU are remembered.
- **At end**: exactly those models are reloaded on their original GPUs (models already running are skipped). The scheduler checks every 5 seconds, so actions happen within a few seconds of the set time.
- **Statuses**: `pending` (waiting), `active` (models are shut down), `expired` (finished one-shot), `cancelled`. Recurring windows return to `pending` after each reload.
- **While active**: loading and switching models is refused for all users (API returns 409). The dashboard shows the window's start and end, a countdown, and disabled load buttons. Unloading still works.
- **Cancel / enable / disable / delete**: *pending* windows can be cancelled (kept in history as `cancelled`) or enabled/disabled (`PATCH /api/v1/windows/{id}`). Cancelling an `active` window reloads its models immediately and allows loading again (if no other window is active). Pending, cancelled and expired windows can be deleted.
- **Failures**: if an unload or reload fails, the error is shown on the window. A recurring window that fails 3 occurrences in a row is cancelled automatically; a one-shot window still expires.
- The server must be running at the end time for models to be reloaded.
- API: `GET/POST /api/v1/windows`, `GET/PATCH/DELETE /api/v1/windows/{id}` (admin only). All actions are recorded in the audit log.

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
