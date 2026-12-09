#Requires -Version 5.1
<#
.SYNOPSIS
  Starts the local API and the monitor website from one obvious folder.

.DESCRIPTION
  This launcher does not register, enable, disable, or edit any existing
  Windows scheduled task. It starts only LocalMonitorCenter's API and UI.
#>
[CmdletBinding()]
param(
    [ValidateSet('dev', 'production')]
    [string]$Mode = 'dev'
)

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
$Node = (Get-Command node.exe -ErrorAction Stop).Source
$Npm = (Get-Command npm.cmd -ErrorAction Stop).Source
$ApiScript = Join-Path $Root 'runtime\monitor-server.mjs'
$PackageFile = Join-Path $Root 'package.json'

if (-not (Test-Path -LiteralPath $ApiScript)) {
    throw "API entrypoint missing: $ApiScript"
}
if (-not (Test-Path -LiteralPath $PackageFile)) {
    throw "Web package missing: $PackageFile"
}

# Start-Process joins ArgumentList into a command line on Windows, so the path
# must retain explicit quotes because the project directory contains a space.
$ApiArgument = '"{0}"' -f $ApiScript
$Api = Start-Process -FilePath $Node -ArgumentList $ApiArgument -WorkingDirectory $Root -WindowStyle Hidden -PassThru
try { $Api.PriorityClass = 'BelowNormal' } catch {}

Push-Location -LiteralPath $Root
try {
    $NpmArgs = if ($Mode -eq 'production') { @('run', 'start') } else { @('run', 'dev') }
    Write-Host 'LocalMonitorCenter is starting at http://127.0.0.1:13000' -ForegroundColor Cyan
    & $Npm @NpmArgs
} finally {
    if ($Api -and -not $Api.HasExited) {
        Stop-Process -Id $Api.Id -ErrorAction SilentlyContinue
    }
    Pop-Location
}
