# One-line installer for FORGE (Windows PowerShell, no Administrator required).
# Usage:
#   irm https://raw.githubusercontent.com/simoncao2000/FORGE/main/scripts/install.ps1 | iex
$ErrorActionPreference = 'Stop'

$ForgeRepo = if ($env:FORGE_REPO) { $env:FORGE_REPO } else { 'simoncao2000/FORGE' }
$ForgeVersion = if ($env:FORGE_VERSION) { $env:FORGE_VERSION } else { 'latest' }
$DefaultBase = if ($env:LOCALAPPDATA) { Join-Path $env:LOCALAPPDATA 'forge' } else { Join-Path $HOME '.forge' }
$ForgeInstallDir = if ($env:FORGE_INSTALL_DIR) { $env:FORGE_INSTALL_DIR } else { $DefaultBase }
$ForgeInstallMethod = if ($env:FORGE_INSTALL_METHOD) { $env:FORGE_INSTALL_METHOD } else { 'auto' }
$ForgeWheelPath = $env:FORGE_WHEEL_PATH
$ForgeNoInit = $env:FORGE_NO_INIT

function Write-ForgeInfo([string]$Message) {
    Write-Host "[forge] $Message"
}

function Find-ForgePython {
    foreach ($cmd in @('py', 'python3', 'python')) {
        $found = Get-Command $cmd -ErrorAction SilentlyContinue
        if (-not $found) { continue }
        $argsList = if ($cmd -eq 'py') { @('-3', '-c', 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)') } else { @('-c', 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)') }
        & $cmd @argsList 2>$null
        if ($LASTEXITCODE -eq 0) {
            return $cmd
        }
    }
    throw 'Python 3.11 or newer is required on PATH.'
}

$PythonCmd = Find-ForgePython
$TempDir = Join-Path ([System.IO.Path]::GetTempPath()) ("forge-install-" + [System.Guid]::NewGuid().ToString('N').Substring(0, 8))
New-Item -ItemType Directory -Path $TempDir -Force | Out-Null

try {
    if ($ForgeWheelPath) {
        if (-not (Test-Path $ForgeWheelPath -PathType Leaf)) {
            throw "FORGE_WHEEL_PATH not found: $ForgeWheelPath"
        }
        $WheelFile = (Resolve-Path $ForgeWheelPath).Path
        Write-ForgeInfo "Using local wheel: $WheelFile"
    }
    else {
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        $ApiUrl = if ($ForgeVersion -eq 'latest') {
            "https://api.github.com/repos/$ForgeRepo/releases/latest"
        }
        else {
            "https://api.github.com/repos/$ForgeRepo/releases/tags/$ForgeVersion"
        }
        Write-ForgeInfo "Fetching release metadata ($ForgeVersion) from $ForgeRepo..."
        $Release = Invoke-RestMethod -Uri $ApiUrl -Headers @{ Accept = 'application/vnd.github+json' }
        $WheelAsset = $Release.assets | Where-Object { $_.name -like '*.whl' } | Select-Object -First 1
        if (-not $WheelAsset) {
            throw 'No .whl asset found in GitHub release.'
        }
        $WheelFile = Join-Path $TempDir $WheelAsset.name
        Write-ForgeInfo "Downloading $($WheelAsset.name) ($($Release.tag_name))..."
        Invoke-WebRequest -Uri $WheelAsset.browser_download_url -OutFile $WheelFile

        $SumsAsset = $Release.assets | Where-Object { $_.name -eq 'SHA256SUMS.txt' } | Select-Object -First 1
        if ($SumsAsset) {
            $SumsFile = Join-Path $TempDir 'SHA256SUMS.txt'
            Invoke-WebRequest -Uri $SumsAsset.browser_download_url -OutFile $SumsFile
            $ExpectedHash = $null
            foreach ($line in Get-Content $SumsFile) {
                $parts = ($line.Trim() -split '\s+')
                if ($parts.Length -ge 2 -and $parts[$parts.Length - 1] -eq $WheelAsset.name) {
                    $ExpectedHash = $parts[0].ToLowerInvariant()
                    break
                }
            }
            if (-not $ExpectedHash) {
                throw "Checksum for $($WheelAsset.name) missing from SHA256SUMS.txt"
            }
            $ActualHash = (Get-FileHash -Path $WheelFile -Algorithm SHA256).Hash.ToLowerInvariant()
            if ($ActualHash -ne $ExpectedHash) {
                throw "SHA-256 mismatch for $($WheelAsset.name): expected $ExpectedHash, got $ActualHash"
            }
            Write-ForgeInfo 'Verified SHA-256 checksum.'
        }
    }

    $Method = $ForgeInstallMethod
    if ($Method -eq 'auto') {
        if (Get-Command uv -ErrorAction SilentlyContinue) {
            $Method = 'uv'
        }
        elseif (Get-Command pipx -ErrorAction SilentlyContinue) {
            $Method = 'pipx'
        }
        else {
            $Method = 'venv'
        }
    }

    Write-ForgeInfo "Installing FORGE via $Method..."
    switch ($Method) {
        'uv' {
            uv tool install --force $WheelFile
            if ($LASTEXITCODE -ne 0) { throw 'uv tool install failed.' }
        }
        'pipx' {
            pipx install --force $WheelFile
            if ($LASTEXITCODE -ne 0) { throw 'pipx install failed.' }
        }
        'venv' {
            $VenvDir = Join-Path $ForgeInstallDir 'venv'
            $VenvPython = Join-Path $VenvDir 'Scripts\python.exe'
            if (-not (Test-Path $VenvPython -PathType Leaf)) {
                if ($PythonCmd -eq 'py') {
                    & py -3 -m venv $VenvDir
                }
                else {
                    & $PythonCmd -m venv $VenvDir
                }
            }
            & $VenvPython -m pip install --upgrade --quiet $WheelFile
            if ($LASTEXITCODE -ne 0) { throw 'pip install failed.' }
        }
        default {
            throw "Unsupported FORGE_INSTALL_METHOD: $Method (use auto, uv, pipx, or venv)"
        }
    }

    if ($Method -eq 'venv') {
        $ForgeBin = Join-Path $ForgeInstallDir 'venv\Scripts\forge.exe'
    }
    else {
        $CmdInfo = Get-Command forge -ErrorAction SilentlyContinue
        $ForgeBin = if ($CmdInfo) { $CmdInfo.Source } else { 'forge' }
    }

    if ($ForgeNoInit -ne '1') {
        & $ForgeBin init | Out-Null
    }

    $VersionOut = & $ForgeBin --version
    Write-ForgeInfo "Installed $VersionOut at $ForgeBin"
    Write-Host ''
    Write-Host 'Next steps:'
    Write-Host "  1. Connect your agent: claude mcp add --scope user forge -- `"$ForgeBin`" mcp"
    Write-Host "     Install agent skill: `"$ForgeBin`" skill --install claude-code"
    Write-Host "  2. Launch dashboard:   `"$ForgeBin`" serve"
    Write-Host "  3. Build Docker labs:  `"$ForgeBin`" runners build --with-postgres"
}
finally {
    Remove-Item -Path $TempDir -Recurse -Force -ErrorAction SilentlyContinue
}
