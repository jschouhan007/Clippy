@echo off
setlocal EnableExtensions

set "CLIPCAT_ROOT=%~dp0"
if "%CLIPCAT_ROOT:~-1%"=="\" set "CLIPCAT_ROOT=%CLIPCAT_ROOT:~0,-1%"

echo ============================================================
echo   ClipCat AI - Enable AMD Radeon DirectML GPU Runtime
echo ============================================================
echo.
echo [1/3] Stopping running ClipCat servers so ONNX DLLs can update cleanly...
call "%CLIPCAT_ROOT%\stop_clipcat.bat"

echo.
echo [2/3] Switching onnxruntime to onnxruntime-directml (DirectX 12 GPU)...
"%CLIPCAT_ROOT%\backend\.venv\Scripts\python.exe" -m pip uninstall -y onnxruntime
"%CLIPCAT_ROOT%\backend\.venv\Scripts\python.exe" -m pip install onnxruntime-directml
if errorlevel 1 (
    echo.
    echo [ERROR] Could not install onnxruntime-directml. Make sure no Python/ClipCat window is still open and retry.
    pause
    exit /b 1
)

echo.
echo [3/3] Verifying DirectML GPU execution provider...
"%CLIPCAT_ROOT%\backend\.venv\Scripts\python.exe" -c "from viralcut.core.resources import get_onnx_execution_providers; print('Active ONNX providers:', get_onnx_execution_providers())"
echo.
echo [OK] Done! Start ClipCat again with start_clipcat.bat to run OCR and Kokoro TTS on your AMD Radeon iGPU.
pause
