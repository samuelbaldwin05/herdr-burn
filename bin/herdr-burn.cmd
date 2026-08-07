@echo off
REM herdr-burn launcher (Windows). Runs the CLI with your Python.
setlocal
set "HERE=%~dp0"
python "%HERE%..\src\cli.py" %*
