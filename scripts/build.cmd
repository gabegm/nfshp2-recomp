@echo off
where py.exe >nul 2>nul
if errorlevel 1 (
    python.exe "%~dp0nfshp2.py" build %*
) else (
    py.exe -3 "%~dp0nfshp2.py" build %*
)
