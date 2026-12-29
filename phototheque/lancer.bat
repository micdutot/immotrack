@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PY=py -3
where py >nul 2>nul || set PY=python
%PY% --version >nul 2>nul
if errorlevel 1 (
  echo Python n'est pas installe. Telechargez-le sur https://www.python.org/downloads/
  echo Cochez "Add Python to PATH" pendant l'installation, puis relancez ce fichier.
  pause
  exit /b 1
)
if not exist .venv\pret.txt (
  echo Premiere installation, une minute environ...
  %PY% -m venv .venv || goto erreur
  .venv\Scripts\python -m pip install --quiet -r requirements.txt || goto erreur
  echo ok> .venv\pret.txt
)
.venv\Scripts\python app.py
if errorlevel 1 goto erreur
exit /b 0
:erreur
echo.
echo Une erreur est survenue, voir le message ci-dessus.
pause
