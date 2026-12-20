@echo off
setlocal
cd /d "%~dp0"
set "TOOLKIT_PYTHON=.venv\Scripts\python.exe"
if not exist "%TOOLKIT_PYTHON%" goto setup
"%TOOLKIT_PYTHON%" -c "import tkinter, pymupdf4llm, pyzotero, fontTools, docx, requests, ocrmypdf, pypdfium2, markdown_it, psutil" >nul 2>nul
if errorlevel 1 goto setup
goto launch

:setup
powershell -NoProfile -File "%~dp0Setup.ps1"
if errorlevel 1 (
    pause
    exit /b 1
)

:launch
"%TOOLKIT_PYTHON%" -m zotero_pdf_toolkit %*
exit /b %errorlevel%
