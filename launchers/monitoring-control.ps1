param(
    [Parameter(Mandatory = $true)]
    [ValidateSet('Pause', 'PauseForce', 'Resume', 'Status')]
    [string]$Mode
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$suiteRoot = Split-Path -Parent $PSScriptRoot
$taskSpecs = @(
    [pscustomobject]@{ Name = 'BiliDynamicWatch_MonitorSuiteCommunity';            Script = (Join-Path $suiteRoot 'apps\bili-dynamic\bili_dynamic_watch.py'); Kind = 'Main' },
    [pscustomobject]@{ Name = 'BiliDynamicWatchdog_MonitorSuiteCommunity';         Script = (Join-Path $suiteRoot 'apps\bili-dynamic\watchdog.py'); Kind = 'Watchdog' },
    [pscustomobject]@{ Name = 'BiliLiveMonitor_MonitorSuiteCommunity';             Script = (Join-Path $suiteRoot 'apps\bili-live\bili_live_monitor.py'); Kind = 'Main' },
    [pscustomobject]@{ Name = 'BiliLiveMonitor_Watchdog_MonitorSuiteCommunity';    Script = (Join-Path $suiteRoot 'apps\bili-live\live_monitor_watchdog.py'); Kind = 'Watchdog' },
    [pscustomobject]@{ Name = 'DouyinLiveRecorder_MonitorSuiteCommunity';          Script = (Join-Path $suiteRoot 'apps\douyin-recorder\start_headless.py'); Kind = 'Main' },
    [pscustomobject]@{ Name = 'DouyinLiveRecorder_Watchdog_MonitorSuiteCommunity'; Script = (Join-Path $suiteRoot 'apps\douyin-recorder\dlr_watchdog.py'); Kind = 'Watchdog' }
)

function Get-ValidatedTasks {
    $validated = @()
    foreach ($spec in $taskSpecs) {
        $task = Get-ScheduledTask -TaskPath '\' -TaskName $spec.Name -ErrorAction Stop
        $actionText = (($task.Actions | ForEach-Object { "$( $_.Execute ) $( $_.Arguments )" }) -join ' ')
        if ($actionText.IndexOf($spec.Script, [StringComparison]::OrdinalIgnoreCase) -lt 0) {
            throw "Scheduled task $($spec.Name) points to an unexpected target. No changes were made."
        }
        $validated += [pscustomobject]@{ Spec = $spec; Task = $task }
    }
    return $validated
}

function Show-MonitorStatus {
    param([array]$ValidatedTasks)

    Write-Host ''
    Write-Host 'Monitor scheduled task status:' -ForegroundColor Cyan
    foreach ($item in $ValidatedTasks) {
        $role = if ($item.Spec.Kind -eq 'Main') { 'Main' } else { 'Watchdog' }
        Write-Host ('  {0,-42} {1,-6} {2}' -f $item.Spec.Name, $role, $item.Task.State)
    }

    $processes = @(Get-CimInstance Win32_Process | Where-Object {
        $commandLine = [string]$_.CommandLine
        $taskSpecs.Script | Where-Object {
            $commandLine.IndexOf($_, [StringComparison]::OrdinalIgnoreCase) -ge 0
        }
    })
    Write-Host ('Related processes: {0}' -f $processes.Count) -ForegroundColor DarkGray
}

function Assert-NoActiveRecording {
    $guardPath = Join-Path (Split-Path -Parent $PSScriptRoot) 'shared\check-recording-idle.ps1'
    $output = @(& powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass `
        -File $guardPath -Scope all 2>&1)
    if ($LASTEXITCODE -ne 0) {
        throw (($output | ForEach-Object { [string]$_ }) -join [Environment]::NewLine)
    }
}

function Stop-TargetProcesses {
    $processes = @(Get-CimInstance Win32_Process | Where-Object {
        $commandLine = [string]$_.CommandLine
        $matched = $false
        foreach ($script in $taskSpecs.Script) {
            if ($commandLine.IndexOf($script, [StringComparison]::OrdinalIgnoreCase) -ge 0) {
                $matched = $true
                break
            }
        }
        $matched
    })

    foreach ($process in $processes) {
        # /T is important here: recorder processes may have ffmpeg children.
        # Killing only Python can leave ffmpeg writing in the background.
        & taskkill.exe /PID $process.ProcessId /T /F 2>$null | Out-Null
    }
}

$validatedTasks = Get-ValidatedTasks

if ($Mode -eq 'Status') {
    Show-MonitorStatus -ValidatedTasks $validatedTasks
    exit 0
}

if ($Mode -in @('Pause', 'PauseForce')) {
    if ($Mode -eq 'Pause') {
        Assert-NoActiveRecording
    }

    $stopOrder = @($validatedTasks | Sort-Object { if ($_.Spec.Kind -eq 'Watchdog') { 0 } else { 1 } })
    foreach ($item in $stopOrder) {
        Disable-ScheduledTask -TaskPath '\' -TaskName $item.Spec.Name | Out-Null
    }
    foreach ($item in $stopOrder) {
        Stop-ScheduledTask -TaskPath '\' -TaskName $item.Spec.Name -ErrorAction SilentlyContinue
    }
    Start-Sleep -Milliseconds 600
    Stop-TargetProcesses

    Write-Host ''
    if ($Mode -eq 'PauseForce') {
        Write-Host 'All three monitors are force-paused, including recorder process trees. The local website remains running.' -ForegroundColor Green
    }
    else {
        Write-Host 'All three monitors are paused. The local website remains running.' -ForegroundColor Green
    }
    Write-Host 'Double-click the resume BAT file when you want to continue.' -ForegroundColor DarkGray
}
elseif ($Mode -eq 'Resume') {
    foreach ($item in $validatedTasks) {
        Enable-ScheduledTask -TaskPath '\' -TaskName $item.Spec.Name | Out-Null
    }
    foreach ($kind in @('Main', 'Watchdog')) {
        foreach ($item in ($validatedTasks | Where-Object { $_.Spec.Kind -eq $kind })) {
            Start-ScheduledTask -TaskPath '\' -TaskName $item.Spec.Name
        }
        Start-Sleep -Milliseconds 800
    }

    Write-Host ''
    Write-Host 'All three monitors and watchdogs are resumed.' -ForegroundColor Green
}

Start-Sleep -Seconds 1
$validatedTasks = Get-ValidatedTasks
Show-MonitorStatus -ValidatedTasks $validatedTasks
