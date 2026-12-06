[CmdletBinding()]
param([string]$CliPath, [switch]$Offline)
$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot
$previousSecret = $env:ZHIHU_ACCESS_SECRET
$previousCli = $env:DEBATEMAP_ZHIHU_CLI
$previousProvider = $env:DEBATEMAP_MODEL_PROVIDER
try {
    # Keep the Access Secret out of installer processes.
    Remove-Item Env:ZHIHU_ACCESS_SECRET -ErrorAction SilentlyContinue
    $python = Join-Path $PSScriptRoot 'backend\.venv\Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $python)) {
        & py -3 -m venv backend/.venv
        if ($LASTEXITCODE -ne 0) { throw 'Install Python 3.11+ with the py launcher.' }
    }
    & $python -c "import sys; sys.exit(sys.version_info < (3,11))"
    if ($LASTEXITCODE -ne 0) { throw 'Python 3.11+ is required.' }
    & $python -m pip install --disable-pip-version-check -r backend/requirements.txt
    if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed.' }
    $env:DEBATEMAP_MODEL_PROVIDER = 'zhida'
    if (-not $Offline) {
        if (-not $CliPath) {
            $candidates = @($previousCli)
            if ($env:ZHIHU_CLI_HOME) { $candidates += Join-Path $env:ZHIHU_CLI_HOME 'current\zhihu-cli.exe' }
            if ($env:LOCALAPPDATA) { $candidates += Join-Path $env:LOCALAPPDATA 'ZhihuCLI\current\zhihu-cli.exe' }
            $found = Get-Command zhihu-cli.exe -CommandType Application -ErrorAction SilentlyContinue
            if ($found) { $candidates += $found.Source }
            $CliPath = $candidates | Where-Object { $_ -and (Test-Path -LiteralPath $_ -PathType Leaf) } | Select-Object -First 1
        }
        if (-not $CliPath) { $CliPath = Read-Host 'Full path to your official zhihu-cli.exe' }
        $cli = Get-Item -LiteralPath $CliPath
        if ($cli.PSIsContainer -or $cli.Extension -ne '.exe') { throw 'Expected the official CLI executable.' }
        $env:DEBATEMAP_ZHIHU_CLI = $cli.FullName
        if ($previousSecret) { $env:ZHIHU_ACCESS_SECRET = $previousSecret }
        else {
            $secret = Read-Host 'Zhihu Access Secret (hidden, local session only)' -AsSecureString
            try {
                if (-not $secret.Length) { throw 'An Access Secret is required for live mode.' }
                $ptr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secret)
                try { $env:ZHIHU_ACCESS_SECRET = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($ptr) }
                finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($ptr) }
            } finally { $secret.Dispose() }
        }
    }
    Write-Host 'Open http://127.0.0.1:8000/ after Uvicorn starts. Ctrl+C stops it.'
    if ($Offline) { Write-Host 'Choose the first mode button (test).' }
    else { Write-Host 'Choose the third mode button (live), then a topic. The initial selection is test.' }
    & $python -m uvicorn backend.local_demo:app --host 127.0.0.1 --port 8000 --workers 1 --no-access-log
    if ($LASTEXITCODE -ne 0) { throw 'Local server stopped with an error.' }
} finally {
    $env:ZHIHU_ACCESS_SECRET = $previousSecret
    $env:DEBATEMAP_ZHIHU_CLI = $previousCli
    $env:DEBATEMAP_MODEL_PROVIDER = $previousProvider
    Pop-Location
}
