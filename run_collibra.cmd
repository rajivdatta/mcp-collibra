@echo off
REM Windows launcher for the Collibra MCP server.
REM Credentials are read from .env in this folder by the Python script.
cd /d "%~dp0"
set PYTHONUNBUFFERED=1
set LOGFILE=%TEMP%\collibra_mcp_%RANDOM%_%RANDOM%.log
".venv\Scripts\python.exe" collibra_mcp.py 2>"%LOGFILE%"
