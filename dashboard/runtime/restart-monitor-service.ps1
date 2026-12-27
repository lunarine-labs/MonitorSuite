#Requires -Version 5.1
[CmdletBinding()]
param(
    [Parameter(Mandatory)]
    [ValidateSet('bili_dynamic', 'bili_live', 'douyin_live')]
    [string]$ServiceId,
    [int]$ExpectedBiliPid = 0,
    [long]$ExpectedStartTicks = 0
)

$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$suiteRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$roamingData = [Environment]::GetFolderPath('ApplicationData')

. (Join-Path $suiteRoot 'shared\community-tasks.ps1')
$specs = @{
    bili_dynamic = @{
        MainTask = '\BiliDynamicWatch_MonitorSuiteCommunity'
        WatchdogTask = '\BiliDynamicWatchdog_MonitorSuiteCommunity'
        ScriptPath = Join-Path $suiteRoot 'apps\bili-dynamic\bili_dynamic_watch.py'
        Runtime = 'bili-dynamic'
        WatchdogScript = 'watchdog.py'
        LockPath = Join-Path $suiteRoot 'apps\bili-dynamic\data\bili_watch.lock'
    }
    bili_live = @{
        MainTask = '\BiliLiveMonitor_MonitorSuiteCommunity'
        WatchdogTask = '\BiliLiveMonitor_Watchdog_MonitorSuiteCommunity'
        ScriptPath = Join-Path $suiteRoot 'apps\bili-live\bili_live_monitor.py'
        Runtime = 'bili-live'
        WatchdogScript = 'live_monitor_watchdog.py'
        LockPath = Join-Path $roamingData 'monitorsuite_community_bili_live\monitor.lock'
    }
    douyin_live = @{
        MainTask = '\DouyinLiveRecorder_MonitorSuiteCommunity'
        WatchdogTask = '\DouyinLiveRecorder_Watchdog_MonitorSuiteCommunity'
        ScriptPath = Join-Path $suiteRoot 'apps\douyin-recorder\start_headless.py'
        Runtime = 'douyin-recorder'
        WatchdogScript = 'dlr_watchdog.py'
        LockPath = $null
    }
}

$spec = $specs[$ServiceId]
function Get-ServiceTask([string]$Name) {
    $task = Get-ScheduledTask -TaskName $Name.TrimStart('\') -TaskPath '\' -ErrorAction Stop
    $entry = if ($Name -eq $spec.MainTask) { $spec.ScriptPath } else {
        Join-Path (Split-Path -Parent $spec.ScriptPath) $spec.WatchdogScript
    }
    Assert-CommunityTask $task $suiteRoot $entry $spec.Runtime
    if ($task.State -eq 'Disabled') { throw 'Resume monitoring before restarting a paused service.' }
    return $task
}

function Assert-Idle {
    if ($ServiceId -notin @('bili_live', 'douyin_live')) { return }
    $guardPath = Join-Path $suiteRoot 'shared\check-recording-idle.ps1'
    $guardOutput = @(& $guardPath -Scope $ServiceId -ExpectedBiliPid $ExpectedBiliPid 2>&1)
    if ($LASTEXITCODE -in @(3, 4)) {
        $guardExit = $LASTEXITCODE
        [Console]::Error.WriteLine(($guardOutput -join [Environment]::NewLine))
        exit (70 + $guardExit)
    }
    if ($LASTEXITCODE -ne 0) { throw 'Recording state could not be checked.' }
}

function Get-ServiceHeartbeat {
    try {
        if ($ServiceId -eq 'bili_dynamic') {
            return [pscustomobject]@{
                ProcessId = [int](Get-Content -LiteralPath $spec.LockPath -Raw -Encoding UTF8 -ErrorAction Stop).Trim()
                Timestamp = [double](Get-Content -LiteralPath (Join-Path $suiteRoot 'apps\bili-dynamic\data\heartbeat.txt') -Raw -Encoding UTF8 -ErrorAction Stop).Trim()
            }
        }
        $healthPath = if ($ServiceId -eq 'bili_live') {
            Join-Path $roamingData 'monitorsuite_community_bili_live\heartbeat.json'
        } else {
            Join-Path $suiteRoot 'apps\douyin-recorder\logs\dlr_health.json'
        }
        $health = Get-Content -LiteralPath $healthPath -Raw -Encoding UTF8 -ErrorAction Stop | ConvertFrom-Json
        $stamp = if ($ServiceId -eq 'bili_live') { $health.last_check_ts } else { $health.last_heartbeat_ts }
        return [pscustomobject]@{ ProcessId = [int]$health.pid; Timestamp = [double]$stamp }
    } catch { return $null }
}

function Stop-ServiceTask([string]$Name) {
    $task = Get-ServiceTask $Name
    if ($task.State -ne 'Ready') {
        Stop-ScheduledTask -InputObject $task -ErrorAction Stop | Out-Null
    }
}

function Start-ServiceTask([string]$Name) {
    $task = Get-ServiceTask $Name
    if ($task.State -eq 'Ready') {
        Start-ScheduledTask -InputObject $task -ErrorAction Stop | Out-Null
    } elseif ($task.State -notin @('Running', 'Queued')) {
        throw "Unexpected task state for $Name ($($task.State))."
    }
}

function Get-ManagedProcesses {
    $bin = Join-Path (Split-Path -Parent $spec.ScriptPath) '.runtime\Scripts'
    Get-CommunityProcesses -Rows @(Get-CommunityPythonRows) -ScriptPath $spec.ScriptPath -RuntimeDirectory $bin
}

function Assert-ExpectedProcess($Rows) {
    if (-not $ExpectedBiliPid -and -not $ExpectedStartTicks) { return }
    $owners = @($Rows | Where-Object {
        $_.ProcessId -eq $ExpectedBiliPid -and $_.CreationDate.ToUniversalTime().Ticks -eq $ExpectedStartTicks
    })
    if ($ServiceId -ne 'bili_live' -or $owners.Count -ne 1) {
        throw 'The approved process has changed. No restart was performed.'
    }
}

# Validate both definitions before stopping either one.
$null = Get-ServiceTask $spec.MainTask
$null = Get-ServiceTask $spec.WatchdogTask
$oldHeartbeat = Get-ServiceHeartbeat
$oldProcesses = @(Get-ManagedProcesses)
Assert-ExpectedProcess $oldProcesses
$oldPids = @($oldProcesses | ForEach-Object ProcessId)
if ($oldHeartbeat) { $oldPids += $oldHeartbeat.ProcessId }
Assert-Idle
# A pending restart must never be inherited by a replacement process.
if ($ExpectedBiliPid) { Assert-ExpectedProcess @(Get-ManagedProcesses) }
$watchdogStarted = $false
$newHeartbeat = $null
try {
    Stop-ServiceTask $spec.WatchdogTask
    # IgnoreNew tasks can accept a start request while an old instance is
    # stopping, without actually launching another process.
    $deadline = [DateTime]::UtcNow.AddSeconds(10)
    while ((Get-ServiceTask $spec.WatchdogTask).State -ne 'Ready') {
        if ([DateTime]::UtcNow -ge $deadline) { throw 'Watchdog did not stop.' }
        Start-Sleep -Milliseconds 250
    }
    # A room may have started while the watchdog was stopping.
    if ($ExpectedBiliPid) { Assert-ExpectedProcess @(Get-ManagedProcesses) }
    Assert-Idle
    Stop-ServiceTask $spec.MainTask
    $deadline = [DateTime]::UtcNow.AddSeconds(10)
    while ((Get-ServiceTask $spec.MainTask).State -ne 'Ready') {
        if ([DateTime]::UtcNow -ge $deadline) { throw 'Monitor task did not stop.' }
        Start-Sleep -Milliseconds 250
    }

    foreach ($process in $oldProcesses) { Stop-CommunityProcess $process }
    $deadline = [DateTime]::UtcNow.AddSeconds(5)
    do {
        $remaining = @(Get-ManagedProcesses)
        if ($remaining.Count -eq 0) { break }
        Start-Sleep -Milliseconds 250
    } while ([DateTime]::UtcNow -lt $deadline)
    if ($remaining.Count -gt 0) { throw 'Old monitor processes did not exit.' }

    if ($spec.LockPath -and (Test-Path -LiteralPath $spec.LockPath)) {
        Remove-Item -LiteralPath $spec.LockPath -Force
    }

    $restartEpoch = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds() / 1000.0
    Start-ServiceTask $spec.MainTask
    # Give the main task exclusive time to obtain its lock. Keep the original
    # requirement of a fresh heartbeat, an owned, changed PID and a live watchdog.
    $deadline = [DateTime]::UtcNow.AddSeconds(40)
    do {
        $candidate = Get-ServiceHeartbeat
        $ownedPids = @((Get-ManagedProcesses) | ForEach-Object ProcessId)
        $mainState = (Get-ServiceTask $spec.MainTask).State
        $changed = $candidate -and $candidate.ProcessId -gt 0 -and $candidate.ProcessId -notin $oldPids
        $owned = $candidate -and $candidate.ProcessId -in $ownedPids
        $fresh = $candidate -and $candidate.Timestamp -ge $restartEpoch
        if ($mainState -eq 'Running' -and $changed -and $owned -and $fresh) {
            if (-not $watchdogStarted) {
                Start-ServiceTask $spec.WatchdogTask
                $watchdogStarted = $true
            }
            if ((Get-ServiceTask $spec.WatchdogTask).State -eq 'Running') {
                $newHeartbeat = $candidate
                break
            }
        }
        Start-Sleep -Milliseconds 500
    } while ([DateTime]::UtcNow -lt $deadline)
    if (-not $newHeartbeat) {
        $watchdogState = (Get-ServiceTask $spec.WatchdogTask).State
        throw "Restart not confirmed (main=$mainState, watchdog=$watchdogState, workers=$($ownedPids.Count), changed=$changed, owned=$owned, fresh=$fresh)."
    }

    [pscustomobject]@{
        ok = $true
        serviceId = $ServiceId
        stoppedPids = @($oldProcesses | ForEach-Object ProcessId)
        startedMainTask = $spec.MainTask
        startedWatchdogTask = $spec.WatchdogTask
        verifiedPid = $newHeartbeat.ProcessId
        heartbeatTimestamp = $newHeartbeat.Timestamp
    } | ConvertTo-Json -Compress
} finally {
    # A failed restart must not accidentally leave recovery disabled.
    if (-not $newHeartbeat) {
        try { Start-ServiceTask $spec.WatchdogTask }
        catch { [Console]::Error.WriteLine('Could not restore the watchdog. Check Task Scheduler.') }
    }
}
