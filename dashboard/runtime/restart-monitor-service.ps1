#Requires -Version 5.1
[CmdletBinding()]
param(
    [Parameter(Mandatory)]
    [ValidateSet('bili_dynamic', 'bili_live', 'douyin_live')]
    [string]$ServiceId
)

$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$suiteRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$roamingData = [Environment]::GetFolderPath('ApplicationData')

$specs = @{
    bili_dynamic = @{
        MainTask = '\BiliDynamicWatch_MonitorSuiteCommunity'
        WatchdogTask = '\BiliDynamicWatchdog_MonitorSuiteCommunity'
        ScriptPath = Join-Path $suiteRoot 'apps\bili-dynamic\bili_dynamic_watch.py'
        RuntimePath = Join-Path $suiteRoot 'apps\bili-dynamic\.runtime\Scripts\pythonw.exe'
        LockPath = Join-Path $suiteRoot 'apps\bili-dynamic\data\bili_watch.lock'
    }
    bili_live = @{
        MainTask = '\BiliLiveMonitor_MonitorSuiteCommunity'
        WatchdogTask = '\BiliLiveMonitor_Watchdog_MonitorSuiteCommunity'
        ScriptPath = Join-Path $suiteRoot 'apps\bili-live\bili_live_monitor.py'
        RuntimePath = Join-Path $suiteRoot 'apps\bili-live\.runtime\Scripts\pythonw.exe'
        LockPath = Join-Path $roamingData 'monitorsuite_community_bili_live\monitor.lock'
    }
    douyin_live = @{
        MainTask = '\DouyinLiveRecorder_MonitorSuiteCommunity'
        WatchdogTask = '\DouyinLiveRecorder_Watchdog_MonitorSuiteCommunity'
        ScriptPath = Join-Path $suiteRoot 'apps\douyin-recorder\start_headless.py'
        RuntimePath = Join-Path $suiteRoot 'apps\douyin-recorder\.runtime\Scripts\pythonw.exe'
        LockPath = $null
    }
}

$spec = $specs[$ServiceId]
foreach ($name in @($spec.MainTask, $spec.WatchdogTask)) {
    $task = Get-ScheduledTask -TaskName $name.TrimStart('\') -TaskPath '\' -ErrorAction Stop
    if ($task.Actions.Count -ne 1 -or $task.Actions[0].WorkingDirectory -ne $suiteRoot) {
        throw 'This task belongs to a different installation.'
    }
}

if ($ServiceId -in @('bili_live', 'douyin_live')) {
    $guardPath = Join-Path $suiteRoot 'shared\check-recording-idle.ps1'
    $guardOutput = @(& powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass `
        -File $guardPath -Scope $ServiceId 2>&1)
    if ($LASTEXITCODE -ne 0) {
        throw (($guardOutput | ForEach-Object { [string]$_ }) -join [Environment]::NewLine)
    }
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
    $expectedScript = [System.IO.Path]::GetFullPath($spec.ScriptPath).ToLowerInvariant()
    return @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object {
        $exe = [string]$_.ExecutablePath
        $command = [string]$_.CommandLine
        $exe -and $command -and
        ([IO.Path]::GetFileName($exe) -match '^pythonw?\.exe$') -and
        ($command.ToLowerInvariant().Contains($expectedScript))
    })
}

# End both tasks first, then remove only an older exact project-owned process.
# This also recovers legacy DETACHED_PROCESS instances left by previous builds.
$oldHeartbeat = Get-ServiceHeartbeat
$oldPids = @((Get-ManagedProcesses) | ForEach-Object ProcessId)
if ($oldHeartbeat) { $oldPids += $oldHeartbeat.ProcessId }
$restartEpoch = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds() / 1000.0
$watchdogStarted = $false
try {
[void](Invoke-TaskCommand @('/End', '/TN', $spec.WatchdogTask))
[void](Invoke-TaskCommand @('/End', '/TN', $spec.MainTask))
Start-Sleep -Milliseconds 700

$managed = @(Get-ManagedProcesses)
foreach ($process in $managed) {
    try {
        Stop-Process -Id $process.ProcessId -Force -ErrorAction Stop
    } catch {
        # A process can exit naturally between CIM enumeration and Stop-Process.
        # Ignore only that benign race; access-denied or a still-live PID fails.
        if (Get-Process -Id $process.ProcessId -ErrorAction SilentlyContinue) {
            throw
        }
    }
}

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
    stoppedPids = @($managed | ForEach-Object ProcessId)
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
