@echo off
chcp 65001 >nul
echo Spustam Dragon's Dogma 2 TEXT TOOL (Flego)...
if exist "%~dp0Dragon's Dogma 2_TEXT_TOOL_Flego.exe" (
    "%~dp0Dragon's Dogma 2_TEXT_TOOL_Flego.exe" %*
) else (
    python "%~dp0dd2_text_tool.py" %*
)
