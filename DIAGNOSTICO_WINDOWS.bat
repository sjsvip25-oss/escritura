@echo off
cd /d "%~dp0"
call INICIAR_WINDOWS.bat --diagnostico > diagnostico.txt 2>&1
type diagnostico.txt
pause
