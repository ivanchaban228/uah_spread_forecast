@echo off
chcp 65001 >nul
cd /d "%~dp0"
title UAH Spread Forecast - Test Runner

echo ============================================================
echo UAH SPREAD FORECAST - TEST RUNNER
echo ============================================================
echo.

set "PYTHON_EXE=%~dp0.venv\Scripts\python.exe"
if not exist "%PYTHON_EXE%" (
    echo ERROR: Не знайдено .venv\Scripts\python.exe
    echo Перевір, що BAT-файл лежить у головній папці проєкту.
    pause
    exit /b 2
)

set "TEST_PACKAGES=%LOCALAPPDATA%\UAH_Spread_Forecast\python_packages"
if not exist "%TEST_PACKAGES%" mkdir "%TEST_PACKAGES%"
if errorlevel 1 (
    echo ERROR: Не вдалося створити папку пакетів: %TEST_PACKAGES%
    pause
    exit /b 2
)

echo Крок 1. Встановлення pytest в окрему папку користувача...
"%PYTHON_EXE%" -m pip install --disable-pip-version-check --target "%TEST_PACKAGES%" pytest
if errorlevel 1 (
    echo.
    echo ERROR: Не вдалося встановити pytest.
    echo Перевір підключення до інтернету та доступ до папки:
    echo %TEST_PACKAGES%
    pause
    exit /b 2
)

set "PYTHONPATH=%TEST_PACKAGES%;%PYTHONPATH%"
echo.
echo Крок 2. Перевірка pytest...
"%PYTHON_EXE%" -m pytest --version
if errorlevel 1 (
    echo ERROR: Python не бачить pytest.
    pause
    exit /b 2
)

echo.
echo Крок 3. Запуск тестів проєкту...
"%PYTHON_EXE%" "%~dp0run_tests_fixed.py"
set "TEST_EXIT=%ERRORLEVEL%"

echo.
if "%TEST_EXIT%"=="0" (
    echo Тестовий процес завершився без помилки.
) else (
    echo Тестовий процес завершився з кодом %TEST_EXIT%.
    echo Переглянь звіт та повний журнал.
)
echo.
pause
exit /b %TEST_EXIT%
