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
function Assert-ServiceTasks {
    foreach ($name in @($spec.MainTask, $spec.WatchdogTask)) {
        $task = Get-ScheduledTask -TaskName $name.TrimStart('\') -TaskPath '\' -ErrorAction Stop
        $entry = if ($name -eq $spec.MainTask) { $spec.ScriptPath } else {
            Join-Path (Split-Path -Parent $spec.ScriptPath) $spec.WatchdogScript
        }
        Assert-CommunityTask $task $suiteRoot $entry $spec.Runtime
        if ($task.State -eq 'Disabled') { throw 'Resume monitoring before restarting a paused service.' }
    }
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

function Invoke-TaskCommand {
    param([Parameter(Mandatory)][string[]]$Arguments)
    $process = Start-Process -FilePath 'schtasks.exe' -ArgumentList $Arguments `
        -WindowStyle Hidden -Wait -PassThru
    return $process.ExitCode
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

Assert-ServiceTasks
# End both tasks first, then remove only an older exact project-owned process.
# This also recovers legacy DETACHED_PROCESS instances left by previous builds.
$oldHeartbeat = Get-ServiceHeartbeat
$oldProcesses = @(Get-ManagedProcesses)
Assert-ExpectedProcess $oldProcesses
$oldPids = @($oldProcesses | ForEach-Object ProcessId)
if ($oldHeartbeat) { $oldPids += $oldHeartbeat.ProcessId }
Assert-Idle
# A pending restart must never be inherited by a replacement process.
if ($ExpectedBiliPid) { Assert-ExpectedProcess @(Get-ManagedProcesses) }
$restartEpoch = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds() / 1000.0
$watchdogStarted = $false
try {
[void](Invoke-TaskCommand @('/End', '/TN', $spec.WatchdogTask))
[void](Invoke-TaskCommand @('/End', '/TN', $spec.MainTask))
Start-Sleep -Milliseconds 700

foreach ($process in $oldProcesses) { Stop-CommunityProcess $process }

$deadline = [DateTime]::UtcNow.AddSeconds(8)
do {
    $remaining = @(Get-ManagedProcesses)
    if ($remaining.Count -eq 0) { break }
    Start-Sleep -Milliseconds 250
} while ([DateTime]::UtcNow -lt $deadline)

if ($remaining.Count -gt 0) {
    throw ('旧监控进程未退出: {0}' -f (($remaining | ForEach-Object ProcessId) -join ','))
}

# The lock is safe to remove only after no matching managed process exists.
if ($spec.LockPath -and (Test-Path -LiteralPath $spec.LockPath)) {
    Remove-Item -LiteralPath $spec.LockPath -Force
}

# Start the authoritative main task first so Task Scheduler owns the long-lived
# process. The watchdog starts second and must not race to create a duplicate.
$mainExit = Invoke-TaskCommand @('/Run', '/TN', $spec.MainTask)
if ($mainExit -ne 0) { throw "主任务启动失败，schtasks exit=$mainExit" }
Start-Sleep -Milliseconds 1200
$watchdogExit = Invoke-TaskCommand @('/Run', '/TN', $spec.WatchdogTask)
if ($watchdogExit -ne 0) { throw "看门狗任务启动失败，schtasks exit=$watchdogExit" }
$watchdogStarted = $true

# Starting a task is not proof that its main process survived the single-instance
# lock. Require a different owned PID plus a new heartbeat, shared by web/mobile.
$deadline = [DateTime]::UtcNow.AddSeconds(40)
$newHeartbeat = $null
do {
    $candidate = Get-ServiceHeartbeat
    $ownedPids = @((Get-ManagedProcesses) | ForEach-Object ProcessId)
    $watchdogRunning = (Get-ScheduledTask -TaskName $spec.WatchdogTask.TrimStart('\') -ErrorAction Stop).State -eq 'Running'
    if ($candidate -and $candidate.ProcessId -gt 0 -and
        $candidate.ProcessId -notin $oldPids -and $candidate.ProcessId -in $ownedPids -and
        $candidate.Timestamp -ge $restartEpoch -and $watchdogRunning) {
        $newHeartbeat = $candidate
        break
    }
    Start-Sleep -Milliseconds 750
} while ([DateTime]::UtcNow -lt $deadline)
if (-not $newHeartbeat) { throw '重启后未确认新的主进程和有效心跳，请检查任务及日志' }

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
    if (-not $watchdogStarted) {
        Start-ScheduledTask -TaskName $spec.WatchdogTask.TrimStart('\') -ErrorAction SilentlyContinue
    }
}
