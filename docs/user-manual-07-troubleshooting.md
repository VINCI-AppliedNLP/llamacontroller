# 7. Troubleshooting

This section lists common issues and solutions for LlamaController.

## Configuration Errors

- **Symptom:** Controller fails to start
- **Solution:** Check paths in `llamacpp-config.yaml` and `models-config.yaml`. Ensure files exist and paths are correct.

## Model Loading Failure

- **Symptom:** Model does not load or status remains "stopped"
- **Solution:** Verify model file path and GPU selection. Check available VRAM and compatibility.

## Loading Disabled During a Scheduled Shutdown

- **Symptom:** Load buttons are disabled, or loading/switching through the API returns `409`
- **Solution:** A [scheduled shutdown](user-manual-06-web-ui.md#scheduled-shutdown-windows) is in progress. Wait for the countdown on the dashboard to finish, or ask the root user to cancel the active schedule.

## Port Conflicts

- **Symptom:** Error about port already in use
- **Solution:** Change port in configuration or stop conflicting process. Default ports: 8081 (GPU 0), 8088 (GPU 1).

## Permission Issues

- **Symptom:** Permission denied when starting llama.cpp
- **Solution:** Ensure executable permissions for llama-server binary.

## GPU Errors

- **Symptom:** Model fails to load on selected GPU
- **Solution:** Confirm CUDA drivers and llama.cpp CUDA support. Check GPU availability and memory.
- **Symptom:** Dashboard shows a GPU as occupied but the owning user is "unknown user" or missing
- **Solution:** LlamaController cannot see other users' processes unless run as an administrator. Set up the elevated GPU process helper (`scripts/gpu_process_helper.py`) and set `gpu_detection.process_snapshot_path` (and optionally `process_snapshot_max_age_seconds`, default 30) in `llamacpp-config.yaml`. A stale or missing snapshot is ignored. See [GPU status detection](gpu-status-detection.md#gpu-process-helper-least-privilege).

## API Authentication Failure

- **Symptom:** API requests return "Unauthorized"
- **Solution:** Use a valid token in the `Authorization` header. Manage tokens in the Web UI.

## Log Analysis

- **Symptom:** Unknown error or unexpected behavior
- **Solution:** Check logs in the Web UI for detailed error messages.

## Other Issues

- **Symptom:** Web UI not accessible
- **Solution:** Ensure controller is running and listening on the correct port.

- **Symptom:** Session timeout or login issues
- **Solution:** Adjust session settings in `auth-config.yaml`.

---
