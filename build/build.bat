@echo off
rem Build installer: dist\Platezhi-Setup-<version>.exe
rem   build\build.bat            - program only (updates, workstations)
rem   build\build.bat with-base  - program + client base from build\golive\base.db (made by tools\go_live.py)
cd /d "%~dp0\.."
set ROOT=%cd%
set EXTRA=
if /i "%1"=="with-base" (
  if not exist "%ROOT%\build\golive\base.db" (
    echo No build\golive\base.db - run: python tools\go_live.py "path\to\file.bak"
    goto :err
  )
  set EXTRA=/DWithBase=1
)
python build\make_icon.py "%ROOT%\build\icon.ico" || goto :err
python -m PyInstaller --noconfirm --clean --windowed --name PlatezhiServer --icon "%ROOT%\build\icon.ico" ^
  --add-data "%ROOT%\app\static;app\static" --add-data "%ROOT%\build\icon.ico;." ^
  --collect-submodules uvicorn --collect-all reportlab --collect-all pdfplumber --collect-all pdfminer ^
  --collect-all pypdfium2 --collect-all py7zr --hidden-import pystray._win32 ^
  --distpath "%ROOT%\dist" --workpath "%ROOT%\build\tmp" --specpath "%ROOT%\build\tmp" server_app.py || goto :err
python -m PyInstaller --noconfirm --clean --onefile --windowed --name Platezhi --icon "%ROOT%\build\icon.ico" ^
  --distpath "%ROOT%\dist" --workpath "%ROOT%\build\tmp" --specpath "%ROOT%\build\tmp" client_app.py || goto :err
for /f %%v in ('python -c "from app.version import VERSION; print(VERSION)"') do set VER=%%v
"%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe" /Q /DAppVersion=%VER% %EXTRA% build\installer.iss || goto :err
if defined EXTRA (echo BUILD OK: dist\Platezhi-Setup-%VER%-with-base.exe) else (echo BUILD OK: dist\Platezhi-Setup-%VER%.exe)
exit /b 0
:err
echo BUILD FAILED
exit /b 1
