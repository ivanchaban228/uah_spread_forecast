@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo UAH SPREAD FORECAST - FIXED TEST RUNNER
echo.
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" run_tests_fixed.py
) else (
    python run_tests_fixed.py
)
set TEST_EXIT=%ERRORLEVEL%
echo.
if "%TEST_EXIT%"=="0" (
    echo Tests finished successfully.
) else (
    echo Tests finished with issues. Check the report location printed above.
)
echo.
pause
exit /b %TEST_EXIT%
