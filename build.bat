@echo off
REM ===== Build LanLink.exe =====  (run this on Windows, in this folder)
echo Installing dependencies...
python -m pip install --upgrade pip
python -m pip install -r requirements.txt pyinstaller
if errorlevel 1 goto :error

echo.
echo Building LanLink.exe ...
pyinstaller --noconfirm --onedir --windowed --name BiggieConnect ^
  --icon icon.ico ^
  --collect-all psutil ^
  --hidden-import pynput.keyboard._win32 ^
  --hidden-import pynput.mouse._win32 ^
  lanlink.py
if errorlevel 1 goto :error

echo.
echo ============================================================
echo  Done!  Your app folder is here:   dist\BiggieConnect\
echo  Copy that whole folder to each PC and run
echo  BiggieConnect\BiggieConnect.exe inside it.
echo ============================================================
pause
exit /b 0

:error
echo.
echo Build failed. Make sure Python 3.9+ is installed and on PATH.
pause
exit /b 1
