@echo off
chcp 65001 >nul
echo Aktualizujem texty z novych patchov / DLC a prenasam existujuci preklad...
if exist "%~dp0Dragon's Dogma 2_TEXT_TOOL_Flego.exe" (
    "%~dp0Dragon's Dogma 2_TEXT_TOOL_Flego.exe" --update-dlc %*
) else (
    python "%~dp0dd2_text_tool.py" --update-dlc %*
)
