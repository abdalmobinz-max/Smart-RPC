$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$RootDir = Split-Path -Parent $PSScriptRoot
$PythonExe = Join-Path $RootDir ".build-venv\Scripts\python.exe"
if (-not (Test-Path $PythonExe)) {
    $PythonExe = "python"
}

$ReleaseDir = Join-Path $PSScriptRoot "release\v2.0.0"
New-Item -ItemType Directory -Path $ReleaseDir -Force | Out-Null

Write-Host "1/3 Building standalone SmartRPC-v2.0.0.exe with PyInstaller..." -ForegroundColor Cyan
& $PythonExe -m PyInstaller --noconfirm --clean SmartRPC.spec
if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller failed with exit code $LASTEXITCODE"
}

$BuiltExe = Join-Path $PSScriptRoot "dist\SmartRPC-v2.0.0.exe"
if (-not (Test-Path $BuiltExe)) {
    throw "Build failed: dist\SmartRPC-v2.0.0.exe not found."
}

$TargetExe = Join-Path $ReleaseDir "SmartRPC-v2.0.0.exe"
Copy-Item -Path $BuiltExe -Destination $TargetExe -Force

Write-Host "2/3 Creating release\v2.0.0\SmartRPC-v2.0.0-source.zip..." -ForegroundColor Cyan
$SourceZip = Join-Path $ReleaseDir "SmartRPC-v2.0.0-source.zip"
$BuildSourceScript = @'
import os
import zipfile

root = os.getcwd()
out_zip = os.path.join(root, "release", "v2.0.0", "SmartRPC-v2.0.0-source.zip")
include_files = [
    "source_code.py",
    "requirements.txt",
    "build.ps1",
    "SmartRPC.spec",
    "rpc_config.example.json",
    "habitly-service-account.example.json",
    "README.md",
]
include_dirs = ["smartrpc", "smart_rpc_extension", "installer", "tests"]
skip_names = {"__pycache__", ".pytest_cache", "rpc_config.json", "habitly-service-account.json", "versioned_icon_cache.json"}

with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
    for rel in include_files:
        full = os.path.join(root, rel)
        if os.path.isfile(full):
            zf.write(full, rel.replace("\\", "/"))
    for d in include_dirs:
        base = os.path.join(root, d)
        for cur, dirs, files in os.walk(base):
            dirs[:] = sorted(x for x in dirs if x not in skip_names)
            for fn in sorted(files):
                if fn in skip_names or fn.endswith((".pyc", ".pyo")):
                    continue
                full = os.path.join(cur, fn)
                rel = os.path.relpath(full, root).replace("\\", "/")
                zf.write(full, rel)
print("Created", out_zip)
'@
$BuildSourceScript | & $PythonExe -
if ($LASTEXITCODE -ne 0) {
    throw "Source zip packaging failed."
}

Write-Host "3/4 Compiling Inno Setup installer release\v2.0.0\SmartRPC-v2.0.0-Setup.exe..." -ForegroundColor Cyan
$IsccCandidates = @(
    "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe",
    "C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
    "C:\Program Files\Inno Setup 6\ISCC.exe"
)
$Iscc = $IsccCandidates | Where-Object { Test-Path $_ } | Select-Object -First 1
if ($Iscc) {
    & $Iscc "installer\SmartRPC.iss"
    if ($LASTEXITCODE -ne 0) {
        throw "ISCC failed with exit code $LASTEXITCODE"
    }
} else {
    Write-Warning "Inno Setup 6 (ISCC.exe) not found; skipping SmartRPC-v2.0.0-Setup.exe."
}

Write-Host "4/4 Cleaning temporary build\ and dist\ folders..." -ForegroundColor Cyan
if (Test-Path (Join-Path $PSScriptRoot "build")) { Remove-Item (Join-Path $PSScriptRoot "build") -Recurse -Force }
if (Test-Path (Join-Path $PSScriptRoot "dist")) { Remove-Item (Join-Path $PSScriptRoot "dist") -Recurse -Force }

Get-ChildItem $ReleaseDir | Select-Object Name, @{Name="SizeMB";Expression={[math]::Round($_.Length / 1MB, 2)}}
