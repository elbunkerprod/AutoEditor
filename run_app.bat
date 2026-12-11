@echo off
rem Lanza la app sin consola. Para ver errores, correr: python app.py
setlocal

rem 1) el venv de WanVideoStudio (si existe; el python del sistema ya tiene faster_whisper)
set VENV_PY=D:\ComfyUI\WanVideoStudio\.venv312\Scripts\pythonw.exe
if exist "%VENV_PY%" (
  start "" "%VENV_PY%" "%~dp0app.py"
  exit /b 0
)

rem 2) pythonw del sistema
for %%P in (pythonw.exe) do set SYSPY=%%~$PATH:P
if defined SYSPY (
  start "" "%SYSPY%" "%~dp0app.py"
  exit /b 0
)

rem 3) fallback: python normal (muestra la consola)
python "%~dp0app.py"
