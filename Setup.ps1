$ErrorActionPreference = 'Stop'
$toolkitVenv = Join-Path $PSScriptRoot '.venv'
$toolkitPython = Join-Path $toolkitVenv 'Scripts\python.exe'
if (-not (Test-Path -LiteralPath $toolkitPython)) {
    if (Get-Command py -ErrorAction SilentlyContinue) {
        & py -3 -m venv --without-pip $toolkitVenv
    } else {
        & python -m venv --without-pip $toolkitVenv
    }
    if ($LASTEXITCODE -ne 0) { throw 'Could not create the virtual environment.' }
}
& $toolkitPython -c 'import sys, tkinter; assert sys.version_info >= (3, 11)'
if ($LASTEXITCODE -ne 0) { throw 'Install Python 3.11+ with Tcl/Tk.' }

$toolkitRequirements = Join-Path $PSScriptRoot 'requirements.txt'
if (Get-Command uv -ErrorAction SilentlyContinue) {
    & uv pip install --python $toolkitPython --cache-dir (Join-Path $PSScriptRoot '.uv-cache') -r $toolkitRequirements
} else {
    & $toolkitPython -m ensurepip --upgrade
    if ($LASTEXITCODE -ne 0) { throw 'Could not initialize pip.' }
    & $toolkitPython -m pip install -r $toolkitRequirements
}
if ($LASTEXITCODE -ne 0) { throw 'Toolkit dependency installation failed.' }
