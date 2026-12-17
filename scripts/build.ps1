$ErrorActionPreference = 'Stop'
$root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
Push-Location -LiteralPath $root
try {
    python -c "import PySide6; print('PYSIDE6_OK', PySide6.__version__)"
    if ($LASTEXITCODE -ne 0) { throw 'PySide6 is required before packaging' }
    python -m unittest discover -s . -p 'test_*.py' -v
    if ($LASTEXITCODE -ne 0) { throw 'Tests failed' }
    python -m PyInstaller --noconfirm --distpath release --workpath build AKAStudio.spec
    if ($LASTEXITCODE -ne 0) { throw 'Packaging failed' }
    $artifact = Get-Item -LiteralPath 'release/AKAStudio.exe'
    $digest = (Get-FileHash -LiteralPath $artifact.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
    "$digest  AKAStudio.exe" | Set-Content -LiteralPath 'release/SHA256SUMS.txt' -Encoding ASCII
    Write-Output "BUILD_OK $($artifact.FullName)"
} finally { Pop-Location }
