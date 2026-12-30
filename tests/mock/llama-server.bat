@echo off
REM Mock llama-server: forwards all llama-server arguments to fake_llama_server.py.
REM Set MOCK_LLAMA_PYTHON to pick the interpreter (defaults to python on PATH).
REM Timing knobs: MOCK_LLAMA_LOAD_SECONDS, MOCK_LLAMA_UNLOAD_SECONDS, MOCK_LLAMA_FAIL=1
if defined MOCK_LLAMA_PYTHON (
    "%MOCK_LLAMA_PYTHON%" "%~dp0fake_llama_server.py" %*
) else (
    python "%~dp0fake_llama_server.py" %*
)
exit /b %ERRORLEVEL%
