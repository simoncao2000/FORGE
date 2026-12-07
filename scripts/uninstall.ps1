# Uninstaller for FORGE (Windows PowerShell, no Administrator required).
# Usage:
#   irm https://raw.githubusercontent.com/simoncao2000/FORGE/main/scripts/uninstall.ps1 | iex
param(
    [switch]$PurgeData,
    [switch]$RemoveRunners
)

$ErrorActionPreference = 'Stop'

$DefaultBase = if ($env:LOCALAPPDATA) { Join-Path $env:LOCALAPPDATA 'forge' } else { Join-Path $HOME '.forge' }
$ForgeInstallDir = if ($env:FORGE_INSTALL_DIR) { $env:FORGE_INSTALL_DIR } else { $DefaultBase }
$ForgeHome = if ($env:FORGE_HOME) { $env:FORGE_HOME } else { $ForgeInstallDir }
$DoPurgeData = $PurgeData.IsPresent -or ($env:FORGE_PURGE_DATA -eq '1')
$DoRemoveRunners = $RemoveRunners.IsPresent -or ($env:FORGE_REMOVE_RUNNERS -eq '1')

function Write-ForgeInfo([string]$Message) {
    Write-Host "[forge] $Message"
}

$ForgeBin = $null
$CmdInfo = Get-Command forge -ErrorAction SilentlyContinue
if ($CmdInfo) {
    $ForgeBin = $CmdInfo.Source
}
else {
    $VenvExe = Join-Path $ForgeInstallDir 'venv\Scripts\forge.exe'
    if (Test-Path $VenvExe -PathType Leaf) {
        $ForgeBin = $VenvExe
    }
}

if ($ForgeBin) {
    Write-ForgeInfo "Disconnecting FORGE from coding agents via $ForgeBin..."
    $UninstallArgs = @('--home', $ForgeHome, 'uninstall', '--yes', '--agents-only')
    if ($DoPurgeData) { $UninstallArgs += '--purge-data' }
    if ($DoRemoveRunners) { $UninstallArgs += '--remove-runners' }
    try {
        & $ForgeBin @UninstallArgs
    }
    catch {
        Write-ForgeInfo 'Agent disconnect finished with warnings; continuing package cleanup.'
    }
}
else {
    Write-ForgeInfo 'forge binary not found; cleaning up known skill files and agent registrations...'
    $SkillRelPaths = @(
        '.claude\skills\forge\SKILL.md',
        '.codex\skills\forge\SKILL.md',
        '.config\opencode\skills\forge\SKILL.md',
        '.gemini\antigravity\skills\forge\SKILL.md'
    )
    foreach ($Rel in $SkillRelPaths) {
        $Target = Join-Path $HOME $Rel
        if (Test-Path $Target -PathType Leaf) {
            Remove-Item -Path $Target -Force
            $ParentDir = Split-Path -Path $Target -Parent
            if ((Test-Path $ParentDir -PathType Container) -and (@(Get-ChildItem -Force $ParentDir).Count -eq 0)) {
                Remove-Item -Path $ParentDir -Force -ErrorAction SilentlyContinue
            }
            Write-ForgeInfo "Removed $Target"
        }
    }
    if (Get-Command claude -ErrorAction SilentlyContinue) {
        & claude mcp remove --scope user forge 2>$null | Out-Null
    }
    if (Get-Command codex -ErrorAction SilentlyContinue) {
        & codex mcp remove forge 2>$null | Out-Null
    }
    if ($DoPurgeData) {
        foreach ($Name in @('forge.db', 'forge.db-wal', 'forge.db-shm', 'config.yaml')) {
            $DataFile = Join-Path $ForgeHome $Name
            if (Test-Path $DataFile -PathType Leaf) {
                Remove-Item -Path $DataFile -Force
            }
        }
    }
    if ($DoRemoveRunners -and (Get-Command docker -ErrorAction SilentlyContinue)) {
        & docker image rm -f forge-runner-polyglot:v1 forge-runner-rust:v1 2>$null | Out-Null
    }
}

$RemovedPkg = $false
if (Get-Command uv -ErrorAction SilentlyContinue) {
    $UvList = (& uv tool list 2>$null | Out-String)
    if ($UvList -match '(?m)(^|\s)forge-mentor(\s|$)') {
        Write-ForgeInfo 'Removing uv tool forge-mentor...'
        & uv tool uninstall forge-mentor
        if ($LASTEXITCODE -eq 0) { $RemovedPkg = $true }
    }
}

if (Get-Command pipx -ErrorAction SilentlyContinue) {
    $PipxList = (& pipx list --short 2>$null | Out-String)
    if ($PipxList -match '(?m)^forge-mentor(\s|$)') {
        Write-ForgeInfo 'Removing pipx package forge-mentor...'
        & pipx uninstall forge-mentor
        if ($LASTEXITCODE -eq 0) { $RemovedPkg = $true }
    }
}

$VenvDir = Join-Path $ForgeInstallDir 'venv'
if (Test-Path $VenvDir -PathType Container) {
    Remove-Item -Path $VenvDir -Recurse -Force
    $RemovedPkg = $true
    Write-ForgeInfo "Removed $VenvDir"
}

if ((Test-Path $ForgeInstallDir -PathType Container) -and (@(Get-ChildItem -Force $ForgeInstallDir).Count -eq 0)) {
    Remove-Item -Path $ForgeInstallDir -Force -ErrorAction SilentlyContinue
}

if ($DoPurgeData -and (Test-Path $ForgeHome -PathType Container) -and (@(Get-ChildItem -Force $ForgeHome).Count -eq 0)) {
    Remove-Item -Path $ForgeHome -Force -ErrorAction SilentlyContinue
}

Write-Host ''
if ($RemovedPkg) {
    Write-ForgeInfo 'FORGE package removed and agents disconnected.'
}
else {
    Write-ForgeInfo 'Agents disconnected (no installer-managed forge-mentor package remained).'
}

if ($DoPurgeData) {
    Write-ForgeInfo "Learner data purged from $ForgeHome."
}
elseif ((Test-Path (Join-Path $ForgeHome 'forge.db')) -or (Test-Path (Join-Path $ForgeHome 'config.yaml'))) {
    Write-ForgeInfo "Learner data preserved at $ForgeHome (re-run with FORGE_PURGE_DATA=1 or -PurgeData to delete it)."
}
