@echo off
setlocal EnableExtensions

REM Resolve project root regardless of where the script is launched from
set "ROOT_DIR=%~dp0"
set "BACKEND_DIR=%ROOT_DIR%backend"
set "FRONTEND_DIR=%ROOT_DIR%apps\web"
set "PYTHON_EXE=%BACKEND_DIR%\.venv\Scripts\python.exe"

echo ============================================================
echo   ClipCat AI - Starting Backend ^& Frontend
echo ============================================================
echo.

if not exist "%PYTHON_EXE%" (
    echo [ERROR] Python virtualenv not found at:
    echo         "%PYTHON_EXE%"
    echo         Create it in backend\.venv before launching.
    pause
    exit /b 1
)

if not exist "%FRONTEND_DIR%\package.json" (
    echo [ERROR] Frontend package.json not found at:
    echo         "%FRONTEND_DIR%\package.json"
    pause
    exit /b 1
)

REM Pick package manager (pnpm preferred, fallback to npm)
set "PKG_MGR=pnpm"
where pnpm >nul 2>&1
if errorlevel 1 (
    set "PKG_MGR=npm"
)

REM Pick Next.js mode: production start if already built, otherwise dev
set "WEB_SCRIPT=dev"
if exist "%FRONTEND_DIR%\.next\BUILD_ID" (
    set "WEB_SCRIPT=start"
)

REM Start Backend (FastAPI / Uvicorn on port 8000) if not already listening
netstat -ano 2>nul | findstr /R /C:":8000 .*LISTENING" >nul
if errorlevel 1 (
    echo [1/2] Starting Backend API ^(http://127.0.0.1:8000^)...
    start "ClipCat AI - Backend (8000)" /BELOWNORMAL /D "%BACKEND_DIR%" cmd /k ".venv\Scripts\python.exe -m uvicorn viralcut.api.app:app --host 127.0.0.1 --port 8000"
) else (
    echo [1/2] Backend already listening on port 8000.
)

REM Start Frontend (Next.js loopback-only on 127.0.0.1:3000) if not already listening
netstat -ano 2>nul | findstr /R /C:":3000 .*LISTENING" >nul
if errorlevel 1 (
    echo [2/2] Starting Frontend UI via %PKG_MGR% run %WEB_SCRIPT% ^(http://127.0.0.1:3000^)...
    start "ClipCat AI - Frontend (3000)" /D "%FRONTEND_DIR%" cmd /k "set HOSTNAME=127.0.0.1 && %PKG_MGR% run %WEB_SCRIPT%"
) else (
    echo [2/2] Frontend already listening on port 3000.
)

echo.
echo Waiting for servers to initialize...
timeout /t 3 /nobreak >nul
start "" "http://127.0.0.1:3000"

echo.
echo   Frontend : http://127.0.0.1:3000 (loopback-only)
echo   Backend  : http://127.0.0.1:8000 (loopback-only)
echo   API Docs : http://127.0.0.1:8000/docs
echo.
echo Both services are running in their own windows. Close those windows to stop them.
timeout /t 4 /nobreak >nul
endlocal
exit /b 0
