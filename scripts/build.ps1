$ErrorActionPreference = 'Stop'
$root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$original = $env:AKA_FAST_BUILD
Push-Location -LiteralPath $root
try {
    python scripts/brand.py
    if ($LASTEXITCODE -ne 0) { throw 'Logo compilation failed' }
    python -m unittest discover -s . -p 'test_*.py'
    if ($LASTEXITCODE -ne 0) { throw 'Tests failed' }
    $env:AKA_FAST_BUILD = '1'
    python -m PyInstaller --noconfirm --distpath release --workpath build/current AKAStudio.spec
    if ($LASTEXITCODE -ne 0) { throw 'Packaging failed' }
    $artifact = Join-Path $root 'release/AKAStudio-Windows-x64.zip'
    Compress-Archive -LiteralPath 'release/AKAStudio' -DestinationPath $artifact -CompressionLevel Optimal -Force
    $digest = (Get-FileHash -LiteralPath $artifact -Algorithm SHA256).Hash.ToLowerInvariant()
    "$digest  AKAStudio-Windows-x64.zip" | Set-Content -LiteralPath 'release/SHA256SUMS.txt' -Encoding ASCII
    Write-Output "BUILD_OK $artifact"
} finally {
    $env:AKA_FAST_BUILD = $original
    Pop-Location
}
