@echo off
cd /d "%~dp0"
echo ============================================================
echo  FlywayMap: building the website data from all downloaded studies
echo  First run takes a while (about 22 GB to read). Later runs reuse
echo  finished work, so you can close this window and run it again.
echo ============================================================
python pipeline\build_all.py --workers 4
if errorlevel 1 (
  echo.
  echo Build failed. See the messages above and clean\mine_errors.log
  pause
  exit /b 1
)
echo.
echo Starting the website...
cd site
start "" http://localhost:8765/index.html
python serve.py
