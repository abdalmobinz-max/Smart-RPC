$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

Write-Host "1/3 Building SmartRPC application bundle with PyInstaller..." -ForegroundColor Cyan
python -m PyInstaller --noconfirm --clean SmartRPC.spec
if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller failed with exit code $LASTEXITCODE"
}

$DistAppDir = Join-Path $PSScriptRoot "dist\SmartRPC"
if (-not (Test-Path (Join-Path $DistAppDir "SmartRPC.exe"))) {
    throw "Build failed: dist\SmartRPC\SmartRPC.exe not found."
}

$ReleaseDir = Join-Path $PSScriptRoot "release"
New-Item -ItemType Directory -Path $ReleaseDir -Force | Out-Null

Write-Host "2/3 Creating release\manual setup.zip..." -ForegroundColor Cyan
$ManualNotes = @"
SmartRPC (v1.0.1) - Manual / Portable Setup
==========================================
1. Extract the entire 'SmartRPC' folder anywhere you want (e.g. C:\Apps\SmartRPC).
2. Double-click 'SmartRPC.exe' to launch.
   (Keep 'SmartRPC.exe' and the '_internal' folder together in the same directory.)
3. Optional: Inside the app -> Settings, click 'Create Desktop & Start Menu Shortcuts'
   and toggle 'Start automatically with Windows' ON/OFF anytime.
"@
Set-Content -Path (Join-Path $DistAppDir "MANUAL_SETUP.txt") -Value $ManualNotes -Encoding UTF8

$ZipPath = Join-Path $ReleaseDir "manual setup.zip"
if (Test-Path $ZipPath) { Remove-Item $ZipPath -Force }
Compress-Archive -Path $DistAppDir -DestinationPath $ZipPath -CompressionLevel Optimal

$IsccCandidates = @(
    "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe",
    "C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
    "C:\Program Files\Inno Setup 6\ISCC.exe"
)
$Iscc = $IsccCandidates | Where-Object { Test-Path $_ } | Select-Object -First 1

if (-not $Iscc) {
    throw "Inno Setup 6 (ISCC.exe) not found. Install it via: winget install JRSoftware.InnoSetup"
}

Write-Host "3/3 Compiling single auto-installer into release\SmartRPC (1.0.1).exe..." -ForegroundColor Cyan
& $Iscc "installer\SmartRPC.iss"
if ($LASTEXITCODE -ne 0) {
    throw "ISCC failed with exit code $LASTEXITCODE"
}

if (Test-Path (Join-Path $ReleaseDir "SmartRPC (1.0.1).exe")) {
    Write-Host "Release artifacts ready in release\:" -ForegroundColor Green
    Get-ChildItem $ReleaseDir | Select-Object Name, @{Name="SizeMB";Expression={[math]::Round($_.Length / 1MB, 2)}}
} else {
    throw "Installer compilation failed."
}
