#Requires -Version 5.1
[CmdletBinding()]
param(
    [ValidateSet('BiliLiveMonitor_MonitorSuiteCommunity')]
    [string]$TaskName = 'BiliLiveMonitor_MonitorSuiteCommunity',
    [string]$HeartbeatPath = (Join-Path ([Environment]::GetFolderPath('ApplicationData')) 'monitorsuite_community_bili_live\heartbeat.json'),
    [ValidateRange(10, 3600)][int]$PollSeconds = 20,
    [ValidateRange(1, 120)][int]$RequiredIdleChecks = 3
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
. (Join-Path $root 'shared\community-tasks.ps1')
$entry = Join-Path $root 'apps\bili-live\bili_live_monitor.py'
$bin = Join-Path $root 'apps\bili-live\.runtime\Scripts'
$guard = Join-Path $root 'shared\check-recording-idle.ps1'
$restart = Join-Path $root 'dashboard\runtime\restart-monitor-service.ps1'
$expectedPath = Join-Path ([Environment]::GetFolderPath('ApplicationData')) 'monitorsuite_community_bili_live\heartbeat.json'
if ([IO.Path]::GetFullPath($HeartbeatPath) -ne $expectedPath) { throw 'Use the Community heartbeat for this installation.' }

function Get-ConfirmedOwner {
    $task = Get-ScheduledTask -TaskPath '\' -TaskName $TaskName -ErrorAction Stop
    Assert-CommunityTask $task $root $entry 'bili-live'
    if ($task.State -ne 'Running') { throw 'The requested monitor is no longer running.' }
    $heartbeat = Get-Content -LiteralPath $HeartbeatPath -Raw -Encoding UTF8 | ConvertFrom-Json
    $workers = @(Get-CommunityProcesses -Rows @(Get-CommunityPythonRows) -ScriptPath $entry -RuntimeDirectory $bin)
    $owners = @($workers | Where-Object { $_.ProcessId -eq [int]$heartbeat.pid })
    if ($owners.Count -ne 1) { throw 'The heartbeat does not identify this installation.' }
    return $owners[0]
}

# A queued restart is valid only for the process that was present on entry.
$owner = Get-ConfirmedOwner
$started = $owner.CreationDate.ToUniversalTime().Ticks
$idleChecks = 0
while ($true) {
    $idle = $false
    try {
        $state = Get-Content -LiteralPath $HeartbeatPath -Raw -Encoding UTF8 | ConvertFrom-Json
        $age = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds() / 1000.0 - [double]$state.last_check_ts
        if ($age -ge -5 -and $age -le 180 -and [int]$state.pid -eq $owner.ProcessId) {
            $null = & $guard -Scope bili_live -ExpectedBiliPid $owner.ProcessId
            $idle = $LASTEXITCODE -eq 0
        }
    } catch { $idle = $false }
    $current = Get-Process -Id $owner.ProcessId -ErrorAction SilentlyContinue
    if (-not $current -or [math]::Abs(($current.StartTime - $owner.CreationDate).TotalMilliseconds) -gt 1) {
        throw 'Monitor changed while waiting. The restart was cancelled.'
    }
    if ($idle) { $idleChecks++ } else { $idleChecks = 0 }
    if ($idleChecks -ge $RequiredIdleChecks) {
        # The restart script verifies the tasks, exact process and recording state again.
        & $restart -ServiceId bili_live -ExpectedBiliPid $owner.ProcessId -ExpectedStartTicks $started
        if ($LASTEXITCODE -notin @(73, 74)) { break }
        $idleChecks = 0
    }
    Start-Sleep -Seconds $PollSeconds
}
