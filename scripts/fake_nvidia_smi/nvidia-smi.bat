@echo off
REM Fake nvidia-smi reporting 3 GPUs (tests/mock reports 4), to tell the two apart.
REM Put this folder on PATH and set gpu_detection.mock_mode: false to simulate a real GPU machine.

REM With MOCK_GPU_STATE_DIR set, also show the memory held by running fake llama-servers
if defined MOCK_GPU_STATE_DIR (
    setlocal
    set "NVIDIA_SMI_MOCK_FILE=%~dp0gpu_output.txt"
    call "%~dp0..\..\tests\mock\nvidia-smi.bat"
) else (
    type "%~dp0gpu_output.txt"
)
