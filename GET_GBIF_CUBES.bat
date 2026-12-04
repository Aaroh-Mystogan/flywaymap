@echo off
cd /d "%~dp0"
echo ============================================================
echo  Requests the two GBIF sighting downloads used to mine ALL species.
echo  You need a free GBIF.org account. Your password is only sent to GBIF.
echo  GBIF takes from minutes to a few hours; this window waits and downloads.
echo  You can close it and run it again later: it continues where it stopped.
echo ============================================================
if exist top500_gbif\cube\requests.json (
  python pipeline\gbif_cube.py --check
) else (
  python pipeline\gbif_cube.py --submit
)
echo.
echo When both files are downloaded, run BUILD_AND_RUN.bat again.
pause
