@echo off
setlocal
cd /d "%~dp0"
set "PYEXE=%LOCALAPPDATA%\Python\pythoncore-3.12-64\python.exe"
if exist "%PYEXE%" (
  "%PYEXE%" -c "import sys; assert sys.version_info[:2] == (3,12)" >nul 2>&1
  if not errorlevel 1 goto known
)
py -3.12 -c "import sys" >nul 2>&1
if not errorlevel 1 goto launcher
py -3.11 -c "import sys" >nul 2>&1
if not errorlevel 1 goto launcher11
py -3.13 -c "import sys" >nul 2>&1
if not errorlevel 1 goto launcher13
python -c "import sys; assert (3,11) <= sys.version_info[:2] <= (3,13)" >nul 2>&1
if not errorlevel 1 goto pathpython
echo ERRO: Python compativel nao localizado.
echo Caminho preferencial: %PYEXE%
goto error
:known
"%PYEXE%" windows_launcher.py %*
goto result
:launcher
py -3.12 windows_launcher.py %*
goto result
:launcher11
py -3.11 windows_launcher.py %*
goto result
:launcher13
py -3.13 windows_launcher.py %*
goto result
:pathpython
python windows_launcher.py %*
:result
if errorlevel 1 goto error
exit /b 0
:error
echo Falha na instalacao ou inicializacao. Consulte diagnostico-instalacao.log, se criado.
pause
exit /b 1
