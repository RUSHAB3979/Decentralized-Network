[CmdletBinding()]
param(
    # Also build the GPUStream folder, which only owners who host live sessions need.
    [switch]$WithSessions
)

$ErrorActionPreference = "Stop"

$projectRoot = Split-Path -Parent $PSScriptRoot
$python = Join-Path $projectRoot "agent\env\Scripts\python.exe"
$pip = Join-Path $projectRoot "agent\env\Scripts\pip.exe"
$spec = Join-Path $PSScriptRoot "GPUProvider.spec"
$build = Join-Path $PSScriptRoot "build"
$dist = Join-Path $PSScriptRoot "dist"

if (-not (Test-Path -LiteralPath $python)) {
    throw "Virtualenv Python was not found at agent\\env\\Scripts\\python.exe."
}

& $pip install pyinstaller
if ($LASTEXITCODE -ne 0) {
    throw "Installing PyInstaller failed with exit code $LASTEXITCODE."
}

& $python -m PyInstaller --noconfirm --clean --workpath $build --distpath $dist $spec
if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller failed with exit code $LASTEXITCODE."
}

$exe = Join-Path $dist "GPUProvider.exe"
if (-not (Test-Path -LiteralPath $exe)) {
    throw "Build completed but did not produce packaging\\dist\\GPUProvider.exe."
}

Write-Output "Built $exe"

if ($WithSessions) {
    & $pip install -r (Join-Path $projectRoot "agent\requirements-sessions.txt")
    if ($LASTEXITCODE -ne 0) {
        throw "Installing the streaming packages failed with exit code $LASTEXITCODE."
    }
    & $python -m PyInstaller --noconfirm --clean --workpath $build --distpath $dist (Join-Path $PSScriptRoot "GPUStream.spec")
    if ($LASTEXITCODE -ne 0) {
        throw "Building GPUStream failed with exit code $LASTEXITCODE."
    }
    # A missing part would only show as "live sessions are off" on an owner's PC.
    $stream = Join-Path $dist "GPUStream\GPUStream.exe"
    & $stream --self-test
    if ($LASTEXITCODE -ne 0) {
        throw "GPUStream was built, but parts of it are missing. See the line above."
    }
    Write-Output "Built $stream. Keep the GPUStream folder beside GPUProvider.exe."
}
