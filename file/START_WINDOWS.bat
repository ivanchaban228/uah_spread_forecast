@echo off
cd /d "%~dp0"
py -m pip install --disable-pip-version-check requests beautifulsoup4 numpy pandas scikit-learn scipy statsmodels torch matplotlib
if errorlevel 1 (echo Помилка встановлення requests & pause & exit /b 1)
py app.py
if errorlevel 1 pause
