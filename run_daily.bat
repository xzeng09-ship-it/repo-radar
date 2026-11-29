@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
if not exist logs mkdir logs

where python >nul 2>nul
if errorlevel 1 (
  set "PY=py -3"
) else (
  set "PY=python"
)

echo [%date% %time%] start >> logs\radar.log
%PY% radar.py run >> logs\radar.log 2>&1
echo [%date% %time%] done >> logs\radar.log

rem Optional: append --enrich to the run line above for Chinese summaries.
endlocal
