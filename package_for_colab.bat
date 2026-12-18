@echo off
setlocal enabledelayedexpansion
cd /d "%~dp0"

set "OUT_ZIP=%~dp0clipcat_backend.zip"
if exist "%OUT_ZIP%" del /f /q "%OUT_ZIP%"

echo Packaging latest backend/src, backend/pyproject.toml, and backend/README.md for Colab and Kaggle...
set "PY_EXE=%~dp0backend\.venv\Scripts\python.exe"
if not exist "%PY_EXE%" set "PY_EXE=python"

"%PY_EXE%" -c "import pathlib, zipfile; root=pathlib.Path.cwd().resolve(); out=root/'clipcat_backend.zip'; zf=zipfile.ZipFile(out,'w',zipfile.ZIP_DEFLATED,compresslevel=6); src=root/'backend'/'src'; [zf.write(p, (pathlib.PurePosixPath('backend/src')/p.relative_to(src).as_posix()).as_posix()) for p in sorted(src.rglob('*')) if p.is_file() and '__pycache__' not in p.parts and not p.name.endswith(('.pyc','.pyo'))]; zf.write(root/'backend'/'pyproject.toml','backend/pyproject.toml'); readme=root/'backend'/'README.md'; zf.write(readme,'backend/README.md') if readme.is_file() else zf.writestr('backend/README.md','# ClipCat AI Backend\n'); zf.close()"
if errorlevel 1 (
  echo Failed to create clipcat_backend.zip.
  exit /b 1
)

if exist "%OUT_ZIP%" (
  echo.
  echo Created: "%OUT_ZIP%"
  echo Upload this POSIX-compatible zip via Kaggle Add Input or Colab Step 2.
) else (
  echo Failed to create clipcat_backend.zip.
  exit /b 1
)
endlocal
