@echo off
cd /d "%~dp0"
set PY=python
where python >/dev/null 2>/dev/null || set PY=py
%PY% -m pip install -q -r requirements.txt
%PY% server.py
pause
