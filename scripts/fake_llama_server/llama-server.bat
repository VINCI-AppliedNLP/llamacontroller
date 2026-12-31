@echo off
REM Fake llama-server.exe for gpu_detection.mock_mode: false. Point llama_cpp.executable_path here.
REM The server itself lives in tests/mock, see there for the MOCK_LLAMA_* settings.
call "%~dp0..\..\tests\mock\llama-server.bat" %*
exit /b %ERRORLEVEL%
