@echo off
REM Fake nvidia-smi reporting 3 GPUs (tests/mock reports 4), to tell the two apart.
REM Put this folder on PATH and set gpu_detection.mock_mode: false to simulate a real GPU machine.

REM CSV queries, and showing the memory of running fake llama-servers
REM (MOCK_GPU_STATE_DIR set), are handled by the tests/mock script
if not "%~1"=="" goto :delegate
if defined MOCK_GPU_STATE_DIR goto :delegate
type "%~dp0gpu_output.txt"
exit /b

:delegate
setlocal
set "NVIDIA_SMI_MOCK_FILE=%~dp0gpu_output.txt"
call "%~dp0..\..\tests\mock\nvidia-smi.bat" %*
