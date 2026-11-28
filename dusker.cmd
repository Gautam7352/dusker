@echo off
setlocal
set "ROOT=%~dp0"
set "CMD=%~1"
if "%CMD%"=="" set "CMD=help"

if /I "%CMD%"=="setup" (
    pushd "%ROOT%agent" && uv sync --python 3.12 --extra dev && popd
    exit /b %ERRORLEVEL%
)
if /I "%CMD%"=="build-daemon" (
    pushd "%ROOT%daemon" && go build -o bin\duskerd.exe .\cmd\duskerd && popd
    exit /b %ERRORLEVEL%
)
if /I "%CMD%"=="test" (
    pushd "%ROOT%agent" && uv run pytest ..\tests -v && popd
    exit /b %ERRORLEVEL%
)
if /I "%CMD%"=="init-vault" (
    pushd "%ROOT%agent" && uv run dusker --config ..\config.yaml init-vault && popd
    exit /b %ERRORLEVEL%
)
if /I "%CMD%"=="collect" (
    pushd "%ROOT%agent" && uv run dusker --config ..\config.yaml collect && popd
    exit /b %ERRORLEVEL%
)
if /I "%CMD%"=="status" (
    pushd "%ROOT%agent" && uv run dusker --config ..\config.yaml status && popd
    exit /b %ERRORLEVEL%
)
if /I "%CMD%"=="dashboard" (
    pushd "%ROOT%agent" && uv run dusker --config ..\config.yaml dashboard --host 127.0.0.1 --port 7860 && popd
    exit /b %ERRORLEVEL%
)
if /I "%CMD%"=="restart" (
    powershell -NoProfile -ExecutionPolicy Bypass -File "%ROOT%scripts\restart.ps1"
    exit /b %ERRORLEVEL%
)
if /I "%CMD%"=="stop" (
    powershell -NoProfile -ExecutionPolicy Bypass -File "%ROOT%scripts\restart.ps1" -StopOnly
    exit /b %ERRORLEVEL%
)

echo Usage: dusker.cmd ^<setup^|build-daemon^|init-vault^|test^|collect^|status^|dashboard^|restart^|stop^>
exit /b 1
