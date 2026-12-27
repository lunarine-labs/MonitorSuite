# This uses real Task Scheduler entries. Never run on a workstation or self-hosted runner.
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
if ($env:GITHUB_ACTIONS -ne 'true' -or $env:RUNNER_ENVIRONMENT -ne 'github-hosted' -or !$IsWindows) {
    throw 'Use a disposable GitHub-hosted Windows runner.'
}
$work = Join-Path $env:RUNNER_TEMP 'Community 安装测试'
if (Test-Path -LiteralPath $work) { throw 'Expected an unused package test directory.' }
New-Item -Path $work -ItemType Directory | Out-Null
$package = Join-Path $env:RUNNER_TEMP 'MonitorSuite-Windows.zip'
python windows/build_release.py $package
$digest = (Get-FileHash -LiteralPath $package -Algorithm SHA256).Hash

function Get-CommunityTasks {
    Get-ScheduledTask -TaskPath '\' | Where-Object { $_.TaskName -match '(^MonitorSuiteCommunity|_MonitorSuiteCommunity$)' }
}

function Invoke-Community([string]$Root, [string]$Mode) {
    $scriptPath = Join-Path $Root 'windows\MonitorSuite.ps1'
    powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File $scriptPath -Mode $Mode -NoBrowser -PythonExe (Get-Command python.exe).Source
}

function Test-Community([string]$Archive, [string]$Name, [string]$Previous) {
    if (@(Get-CommunityTasks).Count) { throw 'Unexpected pre-existing Community task.' }
    $destination = Join-Path $work $Name
    Expand-Archive -LiteralPath $Archive -DestinationPath $destination
    $root = Join-Path $destination 'MonitorSuite'
    $live = 'apps\bili-live\config.json'
    $marker = 'apps\douyin-recorder\config\URL_config.ini'
    if ($Previous) {
        foreach ($file in @($live, 'apps\bili-dynamic\config.yaml', 'apps\twitch-live\config.json', $marker)) {
            $target = Join-Path $root $file
            New-Item -Path (Split-Path -Parent $target) -ItemType Directory -Force | Out-Null
            Copy-Item -LiteralPath (Join-Path $Previous $file) -Destination $target
        }
        $expected = (Get-FileHash -LiteralPath (Join-Path $root $live)).Hash
    }
    try {
        $started = [DateTime]::UtcNow
        Invoke-Community $root 'Start'
        $health = Invoke-RestMethod -Uri 'http://127.0.0.1:19527/api/health' -TimeoutSec 10
        if (!$health.ok -or $health.name -ne 'LocalMonitorCenter') { throw 'API health check failed.' }
        foreach ($route in @('/', '/v2', '/hub', '/annual-story')) {
            $page = Invoke-WebRequest -Uri "http://127.0.0.1:13000$route" -TimeoutSec 10
            if ($page.StatusCode -ne 200 -or $page.Content -notmatch '<html') { throw "Invalid page $route" }
        }
        $signals = @(
            (Join-Path $root 'apps\bili-dynamic\data\heartbeat.txt'),
            (Join-Path $root 'apps\douyin-recorder\logs\dlr_health.json'),
            (Join-Path $env:APPDATA 'monitorsuite_community_bili_live\heartbeat.json')
        )
        $deadline = [DateTime]::UtcNow.AddSeconds(90)
        do {
            Start-Sleep -Seconds 2
            $missing = @($signals | Where-Object {
                $signal = Get-Item -LiteralPath $_ -ErrorAction SilentlyContinue
                !$signal -or !$signal.Length -or $signal.LastWriteTimeUtc -lt $started
            })
        } while ($missing.Count -and [DateTime]::UtcNow -lt $deadline)
        if ($missing.Count) { throw "Missing fresh health files: $missing" }
        $tasks = @(Get-CommunityTasks)
        $running = @($tasks | Where-Object State -eq 'Running')
        if ($tasks.Count -ne 12 -or $running.Count -ne 9) {
            $tasks | Format-Table TaskName, State
            throw 'Unexpected number of installed or running Community tasks.'
        }
        if (Test-Path -LiteralPath (Join-Path $root 'dashboard\node_modules\vinext')) {
            throw 'The Windows package must work without development dependencies.'
        }
        $python = Join-Path $root 'apps\bili-dynamic\.runtime\Scripts\python.exe'
        & $python -c 'import io, qrcode; b=io.BytesIO(); qrcode.make("offline-test").save(b, "PNG"); assert b.getvalue().startswith(b"\x89PNG\r\n\x1a\n")'
        if ($Previous -and (Get-FileHash -LiteralPath (Join-Path $root $live)).Hash -ne $expected) {
            throw 'Existing Bilibili configuration was overwritten.'
        }
        if ($Archive -eq $package) {
            # Run on both empty installs of this build, never on the previous release.
            Push-Location -LiteralPath $root
            try {
                & $python -c 'from shared.robin_control_agent import _task_states; states = _task_states(); assert len(states) == 6 and set(states.values()) == {"Running"}, states'
                $before = Get-Content -Raw -LiteralPath $signals[2] | ConvertFrom-Json
                if ($before.status -ne 'NOT_CONFIGURED' -or $before.rooms.Count -or !$before.pid) {
                    throw 'Expected an empty Bilibili installation before the idle restart.'
                }
                $restart = Join-Path $root 'tools\restart-bili-after-idle.ps1'
                $child = Start-Process -FilePath 'powershell.exe' -ArgumentList @(
                    '-NoProfile','-NonInteractive','-ExecutionPolicy','Bypass','-File',('"{0}"' -f $restart),
                    '-RequiredIdleChecks','2','-PollSeconds','10'
                ) -PassThru -WindowStyle Hidden -RedirectStandardError (Join-Path $work 'restart-error.txt')
                if (!$child.WaitForExit(150000)) { throw 'Idle restart timed out.' }
                if ($child.ExitCode -ne 0) {
                    Get-Content -LiteralPath (Join-Path $work 'restart-error.txt')
                    foreach ($task in @(Get-CommunityTasks | Where-Object TaskName -like 'BiliLive*')) {
                        $info = Get-ScheduledTaskInfo -InputObject $task
                        Write-Host "$($task.TaskName) state=$($task.State), last result=$($info.LastTaskResult)"
                    }
                    $healthAfter = Get-Content -LiteralPath $signals[2] -Raw | ConvertFrom-Json
                    Write-Host "Updated PID=$($healthAfter.pid -ne $before.pid), newer heartbeat=$($healthAfter.last_check_ts -gt $before.last_check_ts)"
                    Get-ChildItem -LiteralPath (Join-Path $root 'var\windows') -Filter '*monitor*.log' |
                        Select-Object Name, Length, LastWriteTimeUtc | Format-Table
                    throw 'Idle restart failed.'
                }
                $after = Get-Content -Raw -LiteralPath $signals[2] | ConvertFrom-Json
                if (!$after.pid -or $after.pid -eq $before.pid -or $after.last_check_ts -le $before.last_check_ts -or
                    $after.status -ne 'NOT_CONFIGURED' -or @(Get-CommunityTasks | Where-Object State -eq 'Running').Count -ne 9) {
                    throw 'Idle restart did not replace the monitor and refresh its heartbeat.'
                }
                Write-Host "$Name passed: task states, idle restart and new heartbeat."
            } finally { Pop-Location }
        }
        Write-Host "$Name passed: four pages, API, three fresh heartbeats, nine active tasks, QR encoding."
        Invoke-Community $root 'Stop'
        if (@(Get-CommunityTasks | Where-Object State -eq 'Running').Count) { throw 'Task still running after Stop.' }
    } finally {
        Invoke-Community $root 'Uninstall'
    }
    if (@(Get-CommunityTasks).Count) { throw 'Community tasks remained after uninstall.' }
    if (!(Test-Path -LiteralPath (Join-Path $root $live))) { throw 'Uninstall removed user configuration.' }
    Write-Host "$Name passed: normal stop and uninstall preserved user configuration."
}

Test-Community $package '首次安装'
# Pin the previous public package for this upgrade test. No user accounts or targets.
$previousZip = Join-Path $work 'previous.zip'
$previousRelease = 'https://github.com/lunarine-labs/MonitorSuite/releases/download/v1.0.0-beta.5'
Invoke-WebRequest "$previousRelease/MonitorSuite-Windows-v1.0.0-beta.5.zip" -OutFile $previousZip
if ((Get-FileHash -LiteralPath $previousZip).Hash -ne '14696d8130720c6bc4847067ed7be4cdb632ccf2b241e7e2ebbcb05db0bfe9f4') {
    throw 'Previous Windows package digest mismatch.'
}
Test-Community $previousZip 'Beta 5'
$oldRoot = Join-Path $work 'Beta 5\MonitorSuite'
# Preserve a distinguishable, valid config even if defaults are identical.
Add-Content -LiteralPath (Join-Path $oldRoot 'apps\bili-live\config.json') -Value ' ' -Encoding utf8
Test-Community $package '升级后' $oldRoot
if ((Get-FileHash -LiteralPath $package).Hash -ne $digest) { throw 'Package changed during testing.' }
Write-Host "Tested ZIP SHA-256 $digest"
