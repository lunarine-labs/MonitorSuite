#Requires -Version 5.1
<#
.SYNOPSIS
  One-click health check: Bilibili dynamic / Bilibili live / Douyin live

.EXAMPLE
  .\check_monitors.ps1
  .\check_monitors.ps1 -Fix
  .\check_monitors.ps1 -Json -NoPause
#>
[CmdletBinding()]
param(
    [switch]$Fix,
    [string]$FixServices,
    [switch]$ValidateFixPaths,
    [switch]$Json,
    [switch]$NoPause
)

$ErrorActionPreference = 'Continue'
try {
    $OutputEncoding = [System.Text.Encoding]::UTF8
    [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
} catch {}

$suiteRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$script:ReportPath = Join-Path $env:TEMP 'monitorsuite_community_health_last.txt'
# A single CIM snapshot is authoritative for one check pass.  The legacy
# checker queried Win32_Process for every main/watchdog lookup, which made one
# dashboard refresh take roughly ten seconds on this machine.  Reusing one
# snapshot keeps all three service judgements time-consistent and cuts latency.
$script:ProcessSnapshot = $null

function Format-Age([double]$Seconds) {
    if ($Seconds -lt 0) { return 'n/a' }
    if ($Seconds -lt 60) { return ('{0:N0}s' -f $Seconds) }
    if ($Seconds -lt 3600) {
        return ('{0:N0}m{1:N0}s' -f [math]::Floor($Seconds / 60), [math]::Floor($Seconds % 60))
    }
    if ($Seconds -lt 86400) { return ('{0:N1}h' -f ($Seconds / 3600)) }
    return ('{0:N1}d' -f ($Seconds / 86400))
}

function Get-AgeFromEpoch([double]$Epoch) {
    if (-not $Epoch -or $Epoch -le 0) { return -1.0 }
    $nowEpoch = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds()
    return [math]::Max(0.0, ($nowEpoch - $Epoch))
}

function Get-FileMtimeAge([string]$Path) {
    if (-not (Test-Path -LiteralPath $Path)) { return -1.0 }
    $mtime = (Get-Item -LiteralPath $Path).LastWriteTimeUtc
    return [math]::Max(0.0, ([DateTime]::UtcNow - $mtime).TotalSeconds)
}

function Find-ProcessesByKeyword {
    param(
        [Parameter(Mandatory)][string[]]$Keywords,
        [string]$ExcludeKeyword = ''
    )
    $result = New-Object System.Collections.ArrayList
    if ($null -eq $script:ProcessSnapshot) {
        try {
            $script:ProcessSnapshot = @(Get-CimInstance -ClassName Win32_Process -ErrorAction SilentlyContinue)
        } catch {
            $script:ProcessSnapshot = @()
        }
    }
    $procs = @($script:ProcessSnapshot)
    foreach ($p in $procs) {
        # These checks target Python entrypoints. Restricting the image name
        # prevents editors/search tools whose command line mentions a script
        # path from being counted as the monitored process.
        if ([string]$p.Name -notmatch '^pythonw?\.exe$') { continue }
        if (-not $p.CommandLine) { continue }
        $cl = [string]$p.CommandLine
        if ($cl.IndexOf($suiteRoot + '\', [StringComparison]::OrdinalIgnoreCase) -lt 0) { continue }
        $hit = $true
        foreach ($kw in $Keywords) {
            if ($cl.IndexOf([string]$kw, [System.StringComparison]::OrdinalIgnoreCase) -lt 0) {
                $hit = $false
                break
            }
        }
        if (-not $hit) { continue }
        if ($ExcludeKeyword) {
            if ($cl.IndexOf([string]$ExcludeKeyword, [System.StringComparison]::OrdinalIgnoreCase) -ge 0) {
                continue
            }
        }
        [void]$result.Add([pscustomobject]@{
            Pid     = [int]$p.ProcessId
            Name    = [string]$p.Name
            CmdLine = $cl
        })
    }
    return $result.ToArray()
}

function Test-PidAlive([int]$ProcessId) {
    if ($ProcessId -le 0) { return $false }
    try {
        $null = Get-Process -Id $ProcessId -ErrorAction Stop
        return $true
    } catch {
        return $false
    }
}

function Test-WatcherPidAlive {
    # 严格校验锁/心跳里记录的 PID，避免 PID 复用造成"假存活"。
    # 条件：进程存在 + 进程名是 python/pythonw + 启动时间 <= 写入参考时间（若有）
    param(
        [int]$ProcessId,
        [datetime]$WrittenAt = [datetime]::MinValue
    )
    if ($ProcessId -le 0) { return $false }
    try {
        $p = Get-Process -Id $ProcessId -ErrorAction Stop
    } catch { return $false }
    if ($p.Name -notmatch '^pythonw?$') { return $false }
    if ($WrittenAt -ne [datetime]::MinValue) {
        try {
            if ($p.StartTime -gt $WrittenAt.AddSeconds(1)) { return $false }
        } catch {
            # StartTime 读取失败（权限不足等）：只靠进程名判定，不再强校时间
        }
    }
    return $true
}

function Write-ColorLine {
    param([string]$Status, [string]$Text)
    $color = switch ($Status) {
        'OK'   { 'Green' }
        'WARN' { 'Yellow' }
        'FAIL' { 'Red' }
        default { 'White' }
    }
    Write-Host $Text -ForegroundColor $color
}

function New-ServiceResult {
    param(
        [string]$Id,
        [string]$Name,
        [string]$Status,
        [bool]$Running,
        [string]$Pids,
        [double]$HeartbeatAge,
        [int]$StaleSec,
        [string]$Detail,
        [bool]$Repairable = $false,
        [scriptblock]$FixAction
    )
    return [pscustomobject]@{
        Id           = $Id
        Name         = $Name
        Status       = $Status
        Running      = $Running
        Pids         = $Pids
        HeartbeatAge = $HeartbeatAge
        StaleSec     = $StaleSec
        Detail       = $Detail
        Repairable   = $Repairable
        FixAction    = $FixAction
    }
}

function Start-AllowlistedTasks {
    param(
        [Parameter(Mandatory)][string]$MainTask,
        [Parameter(Mandatory)][string]$WatchdogTask
    )
    # Repair is intentionally constrained to the six active _MonitorSuiteCommunity tasks.
    # The dashboard never accepts a task name or executable from the browser.
    $ok = $true
    foreach ($taskName in @($MainTask, $WatchdogTask)) {
        try {
            $owned = Get-ScheduledTask -TaskPath '\' -TaskName $taskName.TrimStart('\') -ErrorAction Stop
            if ($owned.Actions.Count -ne 1 -or $owned.Actions[0].WorkingDirectory -ne $suiteRoot) { throw 'Task belongs to a different installation.' }
            $task = Start-Process -FilePath 'schtasks.exe' `
                -ArgumentList @('/Run', '/TN', $taskName) `
                -WindowStyle Hidden -Wait -PassThru
            if ($task.ExitCode -ne 0) { $ok = $false }
        } catch {
            $ok = $false
        }
    }
    return $ok
}

# Heartbeats prove process activity. Evaluate target failures separately so a
# successful room cannot mask another one, or trigger a needless task repair.
function Get-TargetWarnings([string]$service, $state, [double]$staleSeconds) {
    if ($null -eq $state) { return }
    if ($service -eq 'bili_dynamic') {
        $failed = @($state.targets.PSObject.Properties | Where-Object { $_ -and $_.Value.ok -ne $true })
        $limited = @($failed | Where-Object { $_.Value.error_type -eq 'risk_control' })
        if ($limited.Count) {
            $detail = '平台风控影响 {0} 个动态目标' -f $limited.Count
            if ($state.login_state.ok -eq $true -and -not $state.auth_failed) { $detail += '，登录检查正常' }
            $detail
        }
        $other = [math]::Max([int]$state.fetch_failures, $failed.Count) - $limited.Count
        if ($other -gt 0) { '动态抓取失败 {0} 个目标' -f $other }
        return
    }
    if ($service -eq 'bili_live') {
        if ($state.recording_disk.blocked) { '磁盘空间不足，录像暂停' }
        elseif ($state.recording_disk.low) { '剩余空间可能不足以完成录制和打包' }
        $roomIds = @($state.rooms | Where-Object { $_ } | ForEach-Object { [string]$_ })
        $items = @($state.room_states.PSObject.Properties | Where-Object { $_ })
        if ($roomIds.Count -and ($items.Count -ne $roomIds.Count -or @($roomIds | Where-Object { $_ -notin $items.Name }).Count)) {
            '缺少部分直播间状态'
        }
        foreach ($item in $items) {
            $room = $item.Value
            if ($room.status -notin @('LIVE','ROUND','NOT_LIVE')) { '房间检测异常 {0}' -f $item.Name }
            elseif ($room.checked_at_ts -and (Get-AgeFromEpoch $room.checked_at_ts) -gt $staleSeconds) {
                '房间长时间未更新 {0}' -f $item.Name
            }
        }
        return
    }
    if ($service -eq 'douyin_live' -and $null -ne $state.room_probes) {
        $items = @($state.room_probes.PSObject.Properties | Where-Object { $_ })
        if ($items.Count -ne [int]$state.monitoring_count) { '缺少部分房间的探测状态' }
        foreach ($item in $items) {
            $probe = $item.Value
            $last = [math]::Max([double]$probe.started_at, [math]::Max([double]$probe.last_media_ts, [double]$probe.last_success_ts))
            if ($probe.stale -or [int]$probe.failures -ge 5 -or $last -le 0 -or (Get-AgeFromEpoch $last) -gt $staleSeconds) {
                '房间检测异常或长时间未更新'
                break
            }
        }
    }
}

function Test-BiliDynamic {
    $base = (Join-Path $suiteRoot 'apps\bili-dynamic')
    $hbPath = Join-Path $base 'data\heartbeat.txt'
    $healthPath = Join-Path $base 'data\health.json'
    $lockPath = Join-Path $base 'data\bili_watch.lock'
    $stale = 900
    $businessStale = 1800

    $procs = @(Find-ProcessesByKeyword -Keywords @('bili_dynamic_watch.py'))
    $pids = @($procs | ForEach-Object { $_.Pid })

    if (Test-Path -LiteralPath $lockPath) {
        try {
            $lockPid = [int]((Get-Content -LiteralPath $lockPath -Raw).Trim())
            $lockMtime = (Get-Item -LiteralPath $lockPath).LastWriteTime
            if ((Test-WatcherPidAlive -ProcessId $lockPid -WrittenAt $lockMtime) -and ($pids -notcontains $lockPid)) {
                $pids += $lockPid
            }
        } catch {}
    }

    $running = $pids.Count -gt 0
    $hbAge = -1.0
    if (Test-Path -LiteralPath $hbPath) {
        try {
            $epoch = [double]((Get-Content -LiteralPath $hbPath -Raw).Trim())
            $hbAge = Get-AgeFromEpoch $epoch
        } catch { $hbAge = -1.0 }
    }

    $health = $null
    $notes = New-Object System.Collections.Generic.List[string]
    if (Test-Path -LiteralPath $healthPath) {
        try {
            $health = Get-Content -LiteralPath $healthPath -Raw -Encoding UTF8 | ConvertFrom-Json
        } catch {
            $notes.Add('health.json 解析失败') | Out-Null
        }
    } else {
        $notes.Add('缺少 health.json') | Out-Null
    }

    $successAge = -1.0
    $allFailed = 0
    $authFailed = $false
    $deliveryPending = 0
    $deliveryOldestAge = 0.0
    $deliveryMaxAttempts = 0
    $deliveryWarnAge = 900.0
    $deliveryWarnAttempts = 3
    $selfCheckEnabled = $false
    $selfCheckOk = $true
    $selfCheckAge = -1.0
    $selfCheckErrors = @()
    if ($health) {
        if ($health.last_success_fetch_ts) {
            $successAge = Get-AgeFromEpoch ([double]$health.last_success_fetch_ts)
        }
        $allFailed = [int]($health.consecutive_all_failed)
        $authFailed = [bool]$health.auth_failed
        $deliveryPending = [int]($health.delivery_pending_count)
        $deliveryOldestAge = [double]($health.delivery_oldest_pending_age_sec)
        $deliveryMaxAttempts = [int]($health.delivery_max_attempts)
        if ([double]($health.delivery_backlog_warn_seconds) -gt 0) {
            $deliveryWarnAge = [double]($health.delivery_backlog_warn_seconds)
        }
        if ([int]($health.delivery_backlog_warn_attempts) -gt 0) {
            $deliveryWarnAttempts = [int]($health.delivery_backlog_warn_attempts)
        }
        $selfCheckEnabled = [bool]$health.self_check_enabled
        if ($null -ne $health.self_check_ok) { $selfCheckOk = [bool]$health.self_check_ok }
        if ($health.last_self_check_ts) { $selfCheckAge = Get-AgeFromEpoch ([double]$health.last_self_check_ts) }
        if ($health.self_check_errors) { $selfCheckErrors = @($health.self_check_errors) }
    }

    $wd = @(Find-ProcessesByKeyword -Keywords @((Join-Path $suiteRoot 'apps\bili-dynamic\watchdog.py')))
    if ($wd.Count -eq 0) {
        $wd = @(Find-ProcessesByKeyword -Keywords @('watchdog.py') | Where-Object {
            $_.CmdLine -match 'MonitorSuite[\\/]apps[\\/]bili-dynamic[\\/]watchdog\.py'
        })
    }
    if ($wd.Count -eq 0) { $notes.Add('看门狗未运行') | Out-Null }

    $hbOk = ($hbAge -ge 0) -and ($hbAge -le $stale)
    $businessWarn = $false
    foreach ($note in (Get-TargetWarnings 'bili_dynamic' $health $businessStale)) {
        $businessWarn = $true
        $notes.Add($note) | Out-Null
    }
    if ($successAge -gt $businessStale) {
        $businessWarn = $true
        $notes.Add(('成功抓取已超时 {0}' -f (Format-Age $successAge))) | Out-Null
    }
    if ($allFailed -ge 3) {
        $businessWarn = $true
        $notes.Add(('连续全失败 {0}' -f $allFailed)) | Out-Null
    }
    if ($authFailed) {
        $businessWarn = $true
        $notes.Add('Cookie/鉴权失败') | Out-Null
    }
    if ($deliveryPending -gt 0 -and (
            $deliveryOldestAge -ge $deliveryWarnAge -or
            $deliveryMaxAttempts -ge $deliveryWarnAttempts)) {
        $businessWarn = $true
        $notes.Add(('飞书待发 {0} 条，最久 {1}，最高重试 {2} 次' -f `
            $deliveryPending, (Format-Age $deliveryOldestAge), $deliveryMaxAttempts)) | Out-Null
    }
    if ($selfCheckEnabled -and -not $selfCheckOk) {
        $businessWarn = $true
        $selfCheckDetail = if ($selfCheckErrors.Count) { $selfCheckErrors -join '、' } else { '原因未记录' }
        $notes.Add(('每日自检异常：{0}' -f $selfCheckDetail)) | Out-Null
    } elseif ($selfCheckEnabled -and $selfCheckAge -gt 172800) {
        $businessWarn = $true
        $notes.Add(('每日自检已超时 {0}' -f (Format-Age $selfCheckAge))) | Out-Null
    }

    $status = 'FAIL'
    if ($running -and $hbOk) {
        $status = if ($businessWarn -or $wd.Count -eq 0) { 'WARN' } else { 'OK' }
    } elseif (-not $running -and $hbOk) {
        $status = 'WARN'
        $notes.Add('心跳新鲜但未匹配到进程') | Out-Null
    } elseif ($running -and -not $hbOk) {
        if ($hbAge -lt 0) {
            $status = 'WARN'
            $notes.Add('进程在但无心跳') | Out-Null
        } else {
            $status = 'FAIL'
            $notes.Add(('心跳超时 {0}' -f (Format-Age $hbAge))) | Out-Null
        }
    } else {
        $notes.Add('进程未运行') | Out-Null
        if ($hbAge -lt 0) { $notes.Add('无心跳') | Out-Null }
        else { $notes.Add(('心跳陈旧 {0}' -f (Format-Age $hbAge))) | Out-Null }
    }

    $pidText = if ($pids.Count) { ($pids -join ',') } else { '-' }
    $detail = (($notes | Select-Object -Unique) -join '; ')
    $repairable = (-not $running) -or ($wd.Count -eq 0)
    $fix = {
        return (Start-AllowlistedTasks `
            -MainTask '\BiliDynamicWatch_MonitorSuiteCommunity' `
            -WatchdogTask '\BiliDynamicWatchdog_MonitorSuiteCommunity')
    }
    return (New-ServiceResult -Id 'bili_dynamic' -Name 'B站动态' -Status $status -Running $running `
        -Pids $pidText -HeartbeatAge $hbAge -StaleSec $stale -Detail $detail `
        -Repairable $repairable -FixAction $fix)
}

function Test-BiliLive {
    $hbPath = Join-Path $env:APPDATA 'monitorsuite_community_bili_live\heartbeat.json'
    # The monitor intentionally backs off during a network outage. Keep this
    # aligned with heartbeat_check.bat so a healthy backoff is not a failure.
    $stale = 700
    # 业务非健康状态（来自 v19 CheckResult：RATE_LIMITED / NETWORK_DOWN / ERROR）
    $unhealthyStatuses = @('RATE_LIMITED', 'NETWORK_DOWN', 'ERROR')

    $procs = @(Find-ProcessesByKeyword -Keywords @('bili_live_monitor.py'))
    $pids = @($procs | ForEach-Object { $_.Pid })

    $hbAge = -1.0
    $statusText = ''
    $roomsText = ''
    $hbPid = 0
    $notes = New-Object System.Collections.Generic.List[string]

    $hbFileMtime = [datetime]::MinValue
    if (Test-Path -LiteralPath $hbPath) {
        try {
            $hb = Get-Content -LiteralPath $hbPath -Raw -Encoding UTF8 | ConvertFrom-Json
            if ($null -ne $hb.last_check_ts) {
                $hbAge = Get-AgeFromEpoch ([double]$hb.last_check_ts)
            } elseif ($hb.last_check) {
                $dt = [DateTimeOffset]::Parse([string]$hb.last_check)
                $hbAge = [math]::Max(0.0, ([DateTimeOffset]::Now - $dt).TotalSeconds)
            }
            if ($hb.status) { $statusText = [string]$hb.status }
            if ($hb.rooms) { $roomsText = ($hb.rooms -join ',') }
            elseif ($hb.room_id) { $roomsText = [string]$hb.room_id }
            if ($hb.pid) { $hbPid = [int]$hb.pid }
            $hbFileMtime = (Get-Item -LiteralPath $hbPath).LastWriteTime
        } catch {
            $notes.Add('heartbeat.json 解析失败') | Out-Null
            $hbAge = Get-FileMtimeAge $hbPath
        }
    } else {
        $notes.Add('缺少 heartbeat.json') | Out-Null
    }

    # 心跳里带了 pid：cmdline 取不到时也能精确判定存活并显示真实 PID
    # 用 Test-WatcherPidAlive 防止 PID 复用误判（必须 python 名 + 启动早于心跳写入）
    if ($hbPid -gt 0 -and ($pids -notcontains $hbPid)) {
        if (Test-WatcherPidAlive -ProcessId $hbPid -WrittenAt $hbFileMtime) {
            $pids += $hbPid
        }
    }
    $running = $pids.Count -gt 0

    if ($statusText) { $notes.Add(('status={0}' -f $statusText)) | Out-Null }
    if ($roomsText) { $notes.Add(('rooms={0}' -f $roomsText)) | Out-Null }

    # 旁路：独立看门狗 live_monitor_watchdog.py 是否在跑（v19 新增，不在只 WARN 不判死）
    $wd = @(Find-ProcessesByKeyword -Keywords @('live_monitor_watchdog.py'))
    if ($wd.Count -eq 0) { $notes.Add('看门狗未运行') | Out-Null }

    $hbOk = ($hbAge -ge 0) -and ($hbAge -le $stale)
    $businessWarn = $false
    foreach ($note in (Get-TargetWarnings 'bili_live' $hb $stale)) {
        $businessWarn = $true
        $notes.Add($note) | Out-Null
    }
    if ($statusText -and ($unhealthyStatuses -contains $statusText)) {
        $businessWarn = $true
    }

    $status = 'FAIL'
    if ($running -and $hbOk) {
        $status = if ($businessWarn -or $wd.Count -eq 0) { 'WARN' } else { 'OK' }
        if (-not $procs -and $pids.Count -gt 0) {
            $notes.Add('cmdline不可见，心跳pid存活') | Out-Null
        }
    } elseif (-not $running -and $hbOk) {
        $status = 'WARN'
        $notes.Add('未确认到主进程，只有暂时新鲜的旧心跳') | Out-Null
    } elseif ($running -and -not $hbOk) {
        if ($hbAge -lt 0) {
            $status = 'WARN'
            $notes.Add('进程在但无心跳') | Out-Null
        } else {
            $status = 'FAIL'
            $notes.Add(('心跳超时 {0}' -f (Format-Age $hbAge))) | Out-Null
        }
    } else {
        $notes.Add('进程未运行') | Out-Null
        if ($hbAge -lt 0) { $notes.Add('无心跳') | Out-Null }
        else { $notes.Add(('心跳陈旧 {0}' -f (Format-Age $hbAge))) | Out-Null }
    }

    $pidText = if ($pids -and $pids.Count -gt 0) { ($pids -join ',') } elseif ($hbOk) { '?' } else { '-' }
    $detail = (($notes | Select-Object -Unique) -join '; ')
    $repairable = (-not $running) -or ($wd.Count -eq 0)
    $fix = {
        return (Start-AllowlistedTasks `
            -MainTask '\BiliLiveMonitor_MonitorSuiteCommunity' `
            -WatchdogTask '\BiliLiveMonitor_Watchdog_MonitorSuiteCommunity')
    }
    return (New-ServiceResult -Id 'bili_live' -Name 'B站直播间' -Status $status -Running $running `
        -Pids $pidText -HeartbeatAge $hbAge -StaleSec $stale -Detail $detail `
        -Repairable $repairable -FixAction $fix)
}

function Test-DouyinLive {
    $base = (Join-Path $suiteRoot 'apps\douyin-recorder')
    $healthPath = Join-Path $base 'logs\dlr_health.json'
    $leasePath = Join-Path $base 'logs\dlr_main_lease.json'
    $stale = 180
    $businessStale = 900

    $procs = @(Find-ProcessesByKeyword -Keywords @('start_headless.py'))
    $pids = @($procs | ForEach-Object { $_.Pid })
    $notes = New-Object System.Collections.Generic.List[string]
    $health = $null
    $lease = $null
    $hbAge = -1.0
    $businessAge = -1.0
    $monitorAge = -1.0
    $cycleFailures = 0
    $monitorFailures = 0
    $monitoringCount = 0
    $recordingCount = 0
    $diskFreeGB = -1.0
    $diskLimitGB = -1.0
    $generationMatches = $false
    $healthMtime = [datetime]::MinValue

    if (Test-Path -LiteralPath $healthPath) {
        try {
            $health = Get-Content -LiteralPath $healthPath -Raw -Encoding UTF8 | ConvertFrom-Json
            $healthMtime = (Get-Item -LiteralPath $healthPath).LastWriteTime
            $hbAge = Get-AgeFromEpoch ([double]$health.last_heartbeat_ts)
            $businessAge = Get-AgeFromEpoch ([double]$health.last_cycle_ts)
            $monitorAge = Get-AgeFromEpoch ([double]$health.last_monitor_success_ts)
            $cycleFailures = [int]($health.consecutive_cycle_failures)
            $monitorFailures = [int]($health.consecutive_monitor_failures)
            $monitoringCount = [int]($health.monitoring_count)
            $recordingCount = [int]($health.recording_count)
            $diskFreeGB = [double]($health.disk_free_gb)
            $diskLimitGB = [double]($health.disk_limit_gb)
        } catch {
            $notes.Add('dlr_health.json 解析失败') | Out-Null
            $health = $null
            $hbAge = -1.0
        }
    } else {
        $notes.Add('缺少 dlr_health.json') | Out-Null
    }

    if (Test-Path -LiteralPath $leasePath) {
        try {
            $lease = Get-Content -LiteralPath $leasePath -Raw -Encoding UTF8 | ConvertFrom-Json
        } catch {
            $notes.Add('主进程租约解析失败') | Out-Null
        }
    } else {
        $notes.Add('缺少主进程租约') | Out-Null
    }

    if ($health -and $health.pid) {
        $healthPid = [int]$health.pid
        if (($pids -notcontains $healthPid) -and
                (Test-WatcherPidAlive -ProcessId $healthPid -WrittenAt $healthMtime)) {
            $pids += $healthPid
        }
    }
    $running = $pids.Count -gt 0

    if ($health -and $lease) {
        try {
            $generationMatches = (
                [string]$health.instance_id -and
                [string]$health.instance_id -eq [string]$lease.instance_id -and
                [int]$health.pid -eq [int]$lease.pid -and
                [math]::Abs([double]$health.process_started_at - [double]$lease.process_started_at) -le 2
            )
        } catch { $generationMatches = $false }
    }

    $wd = @(Find-ProcessesByKeyword -Keywords @('dlr_watchdog.py'))
    if ($wd.Count -eq 0) { $notes.Add('dlr_看门狗未运行') | Out-Null }

    $hbOk = ($hbAge -ge 0) -and ($hbAge -le $stale)
    $businessWarn = $false
    foreach ($note in (Get-TargetWarnings 'douyin_live' $health $businessStale)) {
        $businessWarn = $true
        $notes.Add($note) | Out-Null
    }
    if (-not $generationMatches) {
        $businessWarn = $true
        $notes.Add('健康文件与主进程租约不匹配') | Out-Null
    }
    if ($businessAge -lt 0 -or $businessAge -gt $businessStale) {
        $businessWarn = $true
        $notes.Add(('业务循环异常，距上次运行 {0}' -f (Format-Age $businessAge))) | Out-Null
    }
    if ($cycleFailures -ge 5) {
        $businessWarn = $true
        $notes.Add(('业务连续失败 {0} 次' -f $cycleFailures)) | Out-Null
    }
    if ($monitoringCount -gt 0 -and ($monitorAge -lt 0 -or $monitorAge -gt $businessStale)) {
        $businessWarn = $true
        $notes.Add(('直播间检测成功时间异常 {0}' -f (Format-Age $monitorAge))) | Out-Null
    }
    if ($monitorFailures -ge 5) {
        $businessWarn = $true
        $notes.Add(('直播间检测连续失败 {0} 次' -f $monitorFailures)) | Out-Null
    }
    if ($diskFreeGB -ge 0 -and $diskLimitGB -ge 0 -and $diskFreeGB -le $diskLimitGB) {
        $businessWarn = $true
        $notes.Add(('磁盘空间不足：剩余 {0:N1}GB，最低要求 {1:N1}GB' -f $diskFreeGB, $diskLimitGB)) | Out-Null
    }
    if ($health) {
        $notes.Add(('监控={0}; 录制={1}' -f $monitoringCount, $recordingCount)) | Out-Null
    }

    $status = 'FAIL'
    if ($running -and $hbOk) {
        $status = if ($businessWarn -or $wd.Count -eq 0) { 'WARN' } else { 'OK' }
    } elseif ($running -and -not $hbOk) {
        $status = 'FAIL'
        if ($hbAge -lt 0) { $notes.Add('无有效运行心跳') | Out-Null }
        else { $notes.Add(('运行心跳超时 {0}' -f (Format-Age $hbAge))) | Out-Null }
    } elseif (-not $running -and $hbOk) {
        $status = 'WARN'
        $notes.Add('健康文件新鲜但未确认到主进程') | Out-Null
    } else {
        $notes.Add('main 进程未运行') | Out-Null
        if ($hbAge -lt 0) { $notes.Add('无有效运行心跳') | Out-Null }
        else { $notes.Add(('运行心跳已停 {0}' -f (Format-Age $hbAge))) | Out-Null }
    }

    $pidText = if ($pids -and $pids.Count -gt 0) { ($pids -join ',') } else { '-' }
    $detail = (($notes | Select-Object -Unique) -join '; ')
    $repairable = (-not $running) -or ($wd.Count -eq 0)
    $fix = {
        return (Start-AllowlistedTasks `
            -MainTask '\DouyinLiveRecorder_MonitorSuiteCommunity' `
            -WatchdogTask '\DouyinLiveRecorder_Watchdog_MonitorSuiteCommunity')
    }
    return (New-ServiceResult -Id 'douyin_live' -Name '抖音直播' -Status $status -Running $running `
        -Pids $pidText -HeartbeatAge $hbAge -StaleSec $stale -Detail $detail `
        -Repairable $repairable -FixAction $fix)
}

function Invoke-AllChecks {
    return @(
        (Test-BiliDynamic),
        (Test-BiliLive),
        (Test-DouyinLive)
    )
}

function Format-ResultLine($r) {
    $age = Format-Age $r.HeartbeatAge
    $detail = if ($r.Detail) { $r.Detail } else { '-' }
    return ('[{0}] {1} | PID={2} | heartbeat={3} (stale>{4}s) | {5}' -f `
        $r.Status, $r.Name, $r.Pids, $age, $r.StaleSec, $detail)
}

function Get-ExitCodeFromResults($results) {
    $statuses = @($results | ForEach-Object { $_.Status })
    if ($statuses -contains 'FAIL') { return 2 }
    if ($statuses -contains 'WARN') { return 1 }
    return 0
}

function Write-Report {
    param($Results, [string]$Title = '三套监控健康检查')
    $lines = New-Object System.Collections.Generic.List[string]
    $header = '=== {0}  {1} ===' -f $Title, (Get-Date -Format 'yyyy-MM-dd HH:mm:ss')
    $lines.Add($header) | Out-Null
    if (-not $Json) {
        Write-Host ''
        Write-Host $header -ForegroundColor Cyan
        Write-Host ''
    }
    foreach ($r in $Results) {
        $line = Format-ResultLine $r
        $lines.Add($line) | Out-Null
        if (-not $Json) {
            Write-ColorLine -Status $r.Status -Text $line
        }
    }
    $failN = @($Results | Where-Object { $_.Status -eq 'FAIL' }).Count
    $warnN = @($Results | Where-Object { $_.Status -eq 'WARN' }).Count
    $okN = @($Results | Where-Object { $_.Status -eq 'OK' }).Count
    if ($failN -eq 0 -and $warnN -eq 0) {
        $summary = ('总评: 全部正常 ({0}/3)' -f $okN)
    } elseif ($failN -gt 0) {
        $summary = ('总评: {0} FAIL, {1} WARN, {2} OK' -f $failN, $warnN, $okN)
    } else {
        $summary = ('总评: {0} WARN, {1} OK' -f $warnN, $okN)
    }
    $lines.Add($summary) | Out-Null
    if (-not $Json) {
        Write-Host ''
        $sc = if ($failN) { 'Red' } elseif ($warnN) { 'Yellow' } else { 'Green' }
        Write-Host $summary -ForegroundColor $sc
        Write-Host ''
        Write-Host ('结果文件: {0}' -f $script:ReportPath) -ForegroundColor DarkGray
    }
    try {
        ($lines -join [Environment]::NewLine) | Set-Content -LiteralPath $script:ReportPath -Encoding UTF8
    } catch {}
    return $summary
}

function Convert-ResultsToJson($results) {
    $payload = @(
        $results | ForEach-Object {
            [pscustomobject]@{
                id            = $_.Id
                name          = $_.Name
                status        = $_.Status
                running       = $_.Running
                pids          = $_.Pids
                heartbeat_age = $_.HeartbeatAge
                stale_sec     = $_.StaleSec
                detail        = $_.Detail
                repairable    = $_.Repairable
            }
        }
    )
    return ($payload | ConvertTo-Json -Depth 5)
}

function Get-RepairPathValidation {
    # This dry validation proves that every repair button resolves to the
    # intended active task. It never starts, stops, enables, or edits a task.
    $specs = @(
        [pscustomobject]@{ id='bili_dynamic'; main='\BiliDynamicWatch_MonitorSuiteCommunity'; watchdog='\BiliDynamicWatchdog_MonitorSuiteCommunity' },
        [pscustomobject]@{ id='bili_live'; main='\BiliLiveMonitor_MonitorSuiteCommunity'; watchdog='\BiliLiveMonitor_Watchdog_MonitorSuiteCommunity' },
        [pscustomobject]@{ id='douyin_live'; main='\DouyinLiveRecorder_MonitorSuiteCommunity'; watchdog='\DouyinLiveRecorder_Watchdog_MonitorSuiteCommunity' }
    )
    $rows = foreach ($spec in $specs) {
        $checks = foreach ($role in @('main','watchdog')) {
            $taskName = [string]$spec.$role
            & schtasks.exe /Query /TN $taskName *> $null
            [pscustomobject]@{ role=$role; task_name=$taskName; exists=($LASTEXITCODE -eq 0) }
        }
        [pscustomobject]@{
            id = $spec.id
            valid = (@($checks | Where-Object { -not $_.exists }).Count -eq 0)
            tasks = @($checks)
        }
    }
    return @($rows)
}

# ---- main ----
$validation = if ($ValidateFixPaths) { @(Get-RepairPathValidation) } else { @() }
if ($ValidateFixPaths) {
    $validation | ConvertTo-Json -Depth 5
    if (@($validation | Where-Object { -not $_.valid }).Count -gt 0) { exit 2 }
    exit 0
}

$results = Invoke-AllChecks

# Determine fix target set ----------------------------------------------
$fixRequested = $false
$toFix = @()
if ($FixServices) {
    $fixRequested = $true
    $ids = @($FixServices -split '[,;\s]+' | Where-Object { $_ })
    # WARN 只有在明确缺少主进程/看门狗时才允许修复；网络、鉴权等
    # 业务告警不会通过重启掩盖。
    $toFix = @($results | Where-Object { $ids -contains $_.Id -and $_.Repairable })
} elseif ($Fix) {
    $fixRequested = $true
    $toFix = @($results | Where-Object { $_.Repairable })
}

if ($Json -and -not $fixRequested) {
    Convert-ResultsToJson $results
    exit (Get-ExitCodeFromResults $results)
}

Write-Report -Results $results | Out-Null

if ($fixRequested) {
    if ($toFix.Count -eq 0) {
        if (-not $Json) { Write-Host '没有匹配的待修复项。' -ForegroundColor Green }
        if ($Json) { Convert-ResultsToJson $results }
    } else {
        if (-not $Json) { Write-Host ('正在拉起 {0} 个服务...' -f $toFix.Count) -ForegroundColor Yellow }
        foreach ($r in $toFix) {
            if (-not $Json) { Write-Host ('  -> {0} ...' -f $r.Name) -NoNewline }
            try {
                $ok = & $r.FixAction
                if (-not $Json) {
                    if ($ok) { Write-Host ' 启动命令已发送' -ForegroundColor Green }
                    else { Write-Host ' 启动失败（路径不存在？）' -ForegroundColor Red }
                }
            } catch {
                if (-not $Json) { Write-Host (' error: {0}' -f $_) -ForegroundColor Red }
            }
        }
        $targetIds = @($toFix | ForEach-Object { $_.Id })
        $deadline = (Get-Date).AddSeconds(30)
        if (-not $Json) { Write-Host '等待新进程和心跳，最长 30 秒...' -ForegroundColor DarkGray }
        do {
            Start-Sleep -Seconds 3
            # A repair may have created new processes, so the next pass must
            # take a fresh process snapshot instead of reusing the pre-repair one.
            $script:ProcessSnapshot = $null
            $results = Invoke-AllChecks
            $stillStarting = @($results | Where-Object {
                $targetIds -contains $_.Id -and
                ($_.Status -eq 'FAIL' -or -not $_.Running -or $_.Detail -match '看门狗未运行')
            }).Count -gt 0
        } while ($stillStarting -and (Get-Date) -lt $deadline)
        Write-Report -Results $results -Title '修复后复检' | Out-Null
        if ($Json) { Convert-ResultsToJson $results }
    }
}

$code = Get-ExitCodeFromResults $results

if (-not $NoPause -and -not $Json) {
    $isInteractive = $false
    try {
        $isInteractive = [Environment]::UserInteractive -and -not [Console]::IsInputRedirected
    } catch { $isInteractive = $true }
    if ($isInteractive) {
        Write-Host '按任意键退出...' -ForegroundColor DarkGray
        try { $null = $Host.UI.RawUI.ReadKey('NoEcho,IncludeKeyDown') } catch {
            try { pause } catch {}
        }
    }
}

exit $code
