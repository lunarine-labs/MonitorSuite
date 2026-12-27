#Requires -Version 5.1
param(
    [ValidateSet('Install','Start','Stop','Uninstall','Status','Login')]
    [string]$Mode = 'Start',
    [switch]$NoBrowser,
    [switch]$ForceStop,
    [string]$PythonExe
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
. (Join-Path $root 'shared\community-tasks.ps1')
$state = Join-Path $root 'var\windows'
$runtimeFile = Join-Path $state 'runtime.json'
$dashboard = Join-Path $root 'dashboard'
$url = 'http://127.0.0.1:13000/'
$tasks = @(
    @{ Name='MonitorSuiteCommunityWeb'; Target='dashboard\runtime\web-server.mjs'; Runtime='node' },
    @{ Name='MonitorSuiteCommunityApi'; Target='dashboard\runtime\monitor-server.mjs'; Runtime='node' },
    @{ Name='RobinControlAgent_MonitorSuiteCommunity'; Target='shared\robin_control_agent.py'; Runtime='bili-dynamic' },
    @{ Name='BiliDynamicWatch_MonitorSuiteCommunity'; Target='apps\bili-dynamic\bili_dynamic_watch.py'; Runtime='bili-dynamic' },
    @{ Name='BiliLiveMonitor_MonitorSuiteCommunity'; Target='apps\bili-live\bili_live_monitor.py'; Runtime='bili-live' },
    @{ Name='DouyinLiveRecorder_MonitorSuiteCommunity'; Target='apps\douyin-recorder\start_headless.py'; Runtime='douyin-recorder' },
    @{ Name='BiliDynamicWatchdog_MonitorSuiteCommunity'; Target='apps\bili-dynamic\watchdog.py'; Runtime='bili-dynamic' },
    @{ Name='BiliLiveMonitor_Watchdog_MonitorSuiteCommunity'; Target='apps\bili-live\live_monitor_watchdog.py'; Runtime='bili-live' },
    @{ Name='DouyinLiveRecorder_Watchdog_MonitorSuiteCommunity'; Target='apps\douyin-recorder\dlr_watchdog.py'; Runtime='douyin-recorder' },
    @{ Name='TwitchLiveMonitor_MonitorSuiteCommunity'; Target='apps\twitch-live\twitch_monitor.py'; Runtime='twitch-live'; Optional='Twitch' },
    @{ Name='TwitchLiveMonitor_Watchdog_MonitorSuiteCommunity'; Target='apps\twitch-live\twitch_watchdog.py'; Runtime='twitch-live'; Optional='Twitch' },
    @{ Name='MonitorSuiteCommunityHub'; Target='dashboard\runtime\hub-supervisor.mjs'; Runtime='node'; Optional='Hub' }
)

function Task-Arguments($spec) {
    Get-CommunityTaskArguments $root (Join-Path $root $spec.Target) $spec.Runtime
}

function Owned-Task($spec) {
    $task = Get-ScheduledTask -TaskPath '\' -TaskName $spec.Name -ErrorAction SilentlyContinue
    if ($task) { Assert-CommunityTask $task $root (Join-Path $root $spec.Target) $spec.Runtime }
    $task
}

function Invoke-Checked([string]$exe, [string[]]$argv) {
    & $exe @argv
    if ($LASTEXITCODE -ne 0) { throw "$exe failed (exit $LASTEXITCODE)." }
}

function Refresh-Path {
    $env:Path = @((Join-Path $root 'dependencies\node'), (Join-Path $root 'dependencies\ffmpeg\bin'),
        $env:Path, [Environment]::GetEnvironmentVariable('Path','Machine'),
        [Environment]::GetEnvironmentVariable('Path','User'),
        (Join-Path $env:LOCALAPPDATA 'Microsoft\WinGet\Links'), (Join-Path $env:ProgramFiles 'nodejs')) -join ';'
}

function Find-Python {
    $choices = @($PythonExe, (Join-Path $root 'dependencies\python\python.exe'),
        (Join-Path $env:LOCALAPPDATA 'Programs\Python\Python312\python.exe'))
    $choices += @((Get-Command python.exe -All -ErrorAction SilentlyContinue).Source)
    $launcher = Get-Command py.exe -ErrorAction SilentlyContinue
    if ($launcher) {
        $launchers = & $launcher.Source -0p 2>$null
        foreach ($entry in $launchers) {
            if ($entry -match '(?i)^\s*-(?:V:)?\S*3\.12\S*\s+(?:\*\s+)?(.+?python\.exe)\s*$') { $choices += $Matches[1] }
        }
    }
    foreach ($candidate in $choices) {
        if (-not $candidate -or $candidate -like '*\WindowsApps\python.exe' -or -not (Test-Path -LiteralPath $candidate)) { continue }
        & $candidate -c 'import sys; sys.exit(0 if sys.version_info[:2] == (3, 12) else 1)' 2>$null
        if ($LASTEXITCODE -eq 0) { return $candidate }
    }
}

function Find-Node {
    $node = Get-Command node.exe -ErrorAction SilentlyContinue
    if (-not $node) { return }
    $version = & $node.Source --version
    if ($LASTEXITCODE -eq 0 -and $version -match '^v(\d+)\.' -and [int]$Matches[1] -ge 24) { return $node.Source }
}

function Install-Local {
    foreach ($spec in $tasks) {
        if ((Owned-Task $spec).State -eq 'Running') { throw 'Stop MonitorSuite before reinstalling dependencies.' }
    }
    Refresh-Path
    $python = Find-Python
    $node = Find-Node
    $missing = @()
    if (-not $python) { $missing += 'Python 3.12 (standard build with venv)' }
    if (-not $node -or -not (Test-Path -LiteralPath (Join-Path (Split-Path -Parent $node) 'npm.cmd'))) {
        $missing += 'Node.js 24+ with npm'
    }
    $ffmpeg = Get-Command ffmpeg.exe -ErrorAction SilentlyContinue
    $ffprobe = Get-Command ffprobe.exe -ErrorAction SilentlyContinue
    if (-not $ffmpeg -or -not $ffprobe) { $missing += 'FFmpeg with ffprobe' }
    if ($missing.Count) { throw "Missing: $($missing -join ', '). See docs/windows.md, then run Start-MonitorSuite.cmd again." }
    New-Item -ItemType Directory -Path $state -Force | Out-Null
    $env:PIP_CACHE_DIR = Join-Path $state 'pip-cache'
    $env:npm_config_cache = Join-Path $state 'npm-cache'
    $env:npm_config_global = 'false'
    $env:npm_config_update_notifier = 'false'
    $env:PYTHONNOUSERSITE = '1'
    foreach ($component in @('bili-dynamic','bili-live','douyin-recorder','twitch-live')) {
        $appRoot = Join-Path $root "apps\$component"
        $venv = Join-Path $appRoot '.runtime'
        $appPython = Join-Path $venv 'Scripts\python.exe'
        if (-not (Test-Path -LiteralPath $appPython)) { Invoke-Checked $python @('-m','venv',$venv) }
        Write-Host "Installing $component dependencies..."
        Invoke-Checked $appPython @('-m','pip','install','--disable-pip-version-check','-r',(Join-Path $appRoot 'requirements.txt'))
    }
    $dynamic = Join-Path $root 'apps\bili-dynamic'
    $dynamicConfig = Join-Path $dynamic 'config.yaml'
    if (-not (Test-Path -LiteralPath $dynamicConfig)) { Copy-Item -LiteralPath (Join-Path $dynamic 'config.yaml.example') -Destination $dynamicConfig }
    $live = Join-Path $root 'apps\bili-live'
    $liveConfig = Join-Path $live 'config.json'
    if (-not (Test-Path -LiteralPath $liveConfig)) {
        Invoke-Checked (Join-Path $live '.runtime\Scripts\python.exe') @((Join-Path $live 'bili_live_monitor.py'),'--gen-config','--config',$liveConfig)
    }
    $twitch = Join-Path $root 'apps\twitch-live'
    $twitchConfig = Join-Path $twitch 'config.json'
    if (-not (Test-Path -LiteralPath $twitchConfig)) { Copy-Item -LiteralPath (Join-Path $twitch 'config.example.json') -Destination $twitchConfig }
    $douyinCfg = Join-Path $root 'apps\douyin-recorder\config'
    New-Item -ItemType Directory -Path $douyinCfg -Force | Out-Null
    $urls = Join-Path $douyinCfg 'URL_config.ini'
    if (-not (Test-Path -LiteralPath $urls)) { [IO.File]::WriteAllText($urls, '', [Text.UTF8Encoding]::new($false)) }
    $npm = Join-Path (Split-Path -Parent $node) 'npm.cmd'
    Push-Location -LiteralPath $dashboard
    try {
        if (Test-Path -LiteralPath 'dist\server\index.js') {
            Invoke-Checked $npm @('ci','--omit=dev','--no-audit','--no-fund')
        } else {
            Invoke-Checked $npm @('ci','--no-audit','--no-fund')
            Invoke-Checked $npm @('run','build')
        }
    } finally { Pop-Location }
    $runtime = @{ root=$root; node=$node; ffmpeg=$ffmpeg.Source; ffprobe=$ffprobe.Source }
    $runtime | ConvertTo-Json | Set-Content -LiteralPath $runtimeFile -Encoding UTF8
    $principal = New-ScheduledTaskPrincipal -UserId ([Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType Interactive -RunLevel Limited
    $settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
    foreach ($spec in $tasks) {
        if (Owned-Task $spec) { continue }
        $action = New-ScheduledTaskAction -Execute "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe" -Argument (Task-Arguments $spec) -WorkingDirectory $root
        Register-ScheduledTask -TaskName $spec.Name -TaskPath '\' -Action $action -Principal $principal -Settings $settings -Description 'MonitorSuite Community (start on demand)' | Out-Null
    }
}

function Test-Listening([int]$port) {
    $client = New-Object Net.Sockets.TcpClient
    try { $client.Connect('127.0.0.1', $port); return $true } catch { return $false } finally { $client.Dispose() }
}

function Test-LocalDashboard {
    # The API accepts TCP connections while rebuilding its state, before it
    # can serve a snapshot. Do not open the browser on a startup 503.
    try {
        $health = Invoke-RestMethod -UseBasicParsing -Uri 'http://127.0.0.1:19527/api/health' -TimeoutSec 3 -MaximumRedirection 0 -ErrorAction Stop
        if ($health.ok -isnot [bool] -or !$health.ok -or $health.name -cne 'LocalMonitorCenter') { return $false }
        $page = Invoke-WebRequest -UseBasicParsing -Uri $url -TimeoutSec 3 -MaximumRedirection 0 -ErrorAction Stop
        return $page.StatusCode -eq 200
    } catch { return $false }
}

function Start-Local {
    $saved = Get-Content -LiteralPath $runtimeFile -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($saved.root -ne $root) { throw 'Installation moved. Uninstall from the original folder before moving it.' }
    $twitch = Get-Content -LiteralPath (Join-Path $root 'apps\twitch-live\config.json') -Raw -Encoding UTF8 | ConvertFrom-Json
    $hub = Test-Path -LiteralPath (Join-Path $dashboard '.env')
    $start = @($tasks | Where-Object { -not $_.Optional -or ($_.Optional -eq 'Twitch' -and $twitch.enabled) -or ($_.Optional -eq 'Hub' -and $hub) })
    foreach ($item in @(@{Name='MonitorSuiteCommunityWeb';Port=13000}, @{Name='MonitorSuiteCommunityApi';Port=19527}, @{Name='MonitorSuiteCommunityHub';Port=19530})) {
        $spec = $start | Where-Object Name -eq $item.Name
        if ($spec -and (Owned-Task $spec).State -ne 'Running' -and (Test-Listening $item.Port)) { throw "Port $($item.Port) is already in use." }
    }
    foreach ($spec in $start) {
        $task = Owned-Task $spec
        if (-not $task) { throw 'Installation is incomplete. Run Install again.' }
        if ($task.State -eq 'Disabled') { Enable-ScheduledTask -TaskName $spec.Name -TaskPath '\' | Out-Null }
        if ($task.State -ne 'Running') { Start-ScheduledTask -TaskName $spec.Name -TaskPath '\' }
    }
    $deadline = [DateTime]::UtcNow.AddSeconds(45)
    do {
        if (Test-LocalDashboard) {
            Write-Host "MonitorSuite: $url"
            if (-not $NoBrowser) { Start-Process $url }
            return
        }
        Start-Sleep -Milliseconds 500
    } while ([DateTime]::UtcNow -lt $deadline)
    throw "Dashboard startup did not complete. See $state\*.log and run Status."
}

function Stop-Local {
    $owned = @($tasks | Where-Object { Owned-Task $_ })
    $active = @($owned | Where-Object { (Owned-Task $_).State -eq 'Running' })
    if (-not $ForceStop) {
        # A monitor started by its watchdog can outlive a stopped scheduler task.
        # Never skip the recording check for a detached process we would terminate.
        $checkRuntimes = @($active | ForEach-Object { $_.Runtime })
        $pythonRows = @(Get-CommunityPythonRows)
        foreach ($spec in $owned) {
            if ($spec.Runtime -notin @('bili-live','douyin-recorder','twitch-live') -or
                $spec.Runtime -in $checkRuntimes) { continue }
            $bin = Join-Path $root "apps\$($spec.Runtime)\.runtime\Scripts"
            $entryPath = Join-Path $root $spec.Target
            if (@(Get-CommunityProcesses -Rows $pythonRows -ScriptPath $entryPath -RuntimeDirectory $bin).Count) {
                $checkRuntimes += $spec.Runtime
            }
        }
        foreach ($entry in @(@{Runtime='bili-live';Scope='bili_live'}, @{Runtime='douyin-recorder';Scope='douyin_live'})) {
            if ($entry.Runtime -in $checkRuntimes) {
                try { Invoke-Checked 'powershell.exe' @('-NoProfile','-ExecutionPolicy','Bypass','-File',(Join-Path $root 'shared\check-recording-idle.ps1'),'-Scope',$entry.Scope) }
                catch { throw 'Recording check blocked this operation. Confirm recordings have finished before using Stop-MonitorSuite.cmd -ForceStop or Uninstall-MonitorSuite.cmd -ForceStop.' }
            }
        }
        if ('twitch-live' -in $checkRuntimes) {
            $info = Get-Content -LiteralPath (Join-Path $root 'apps\twitch-live\data\health.json') -Raw -Encoding UTF8 | ConvertFrom-Json
            if ($info.recording_count -ne 0) { throw 'Twitch may be recording. Wait for it to finish. If you have independently confirmed there is no active recording, use -ForceStop with the stop or uninstall command.' }
        }
    }
    foreach ($spec in ($active | Sort-Object { if ($_.Name -like '*Watchdog*') { 0 } else { 1 } })) {
        Stop-ScheduledTask -TaskName $spec.Name -TaskPath '\'
    }
    # Recheck exact entry points and process identity for detached workers.
    $rows = @(Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='pythonw.exe' OR Name='node.exe'" -ErrorAction Stop)
    foreach ($spec in $owned) {
        if (-not $ForceStop -and $spec.Runtime -in @('bili-live','douyin-recorder','twitch-live') -and
            $spec.Runtime -notin $checkRuntimes) { continue }
        $scriptPath = Join-Path $root $spec.Target
        if ($spec.Runtime -eq 'node') {
            if (-not (Test-Path -LiteralPath $runtimeFile)) { continue }
            $node = (Get-Content -LiteralPath $runtimeFile -Raw -Encoding UTF8 | ConvertFrom-Json).node
            if (-not $node) { throw 'Missing Node runtime path.' }
            $processes = @(Get-CommunityProcesses -Rows $rows -ScriptPath $scriptPath -NodePath $node)
        } else {
            $bin = Join-Path $root "apps\$($spec.Runtime)\.runtime\Scripts"
            $processes = @(Get-CommunityProcesses -Rows $rows -ScriptPath $scriptPath -RuntimeDirectory $bin)
        }
        foreach ($process in $processes) { Stop-CommunityProcess $process -Tree }
    }
}

switch ($Mode) {
    'Install' { Install-Local; Start-Local }
    'Start' {
        if (-not (Test-Path -LiteralPath $runtimeFile) -or -not (Owned-Task $tasks[0])) { Install-Local }
        Start-Local
    }
    'Stop' { Stop-Local; Write-Host 'MonitorSuite stopped.' }
    'Uninstall' {
        Stop-Local
        foreach ($spec in $tasks) {
            if (Owned-Task $spec) { Unregister-ScheduledTask -TaskName $spec.Name -TaskPath '\' -Confirm:$false }
        }
        $key = 'HKCU:\Software\Microsoft\Edge\NativeMessagingHosts\com.monitorsuite.community_live_guard'
        if (Test-Path -LiteralPath $key) {
            $registered = (Get-Item -LiteralPath $key).GetValue('')
            if ($registered -eq (Join-Path $root 'extensions\edge-live-guard\native-host.json')) {
                Remove-Item -LiteralPath $key
            }
        }
        Write-Host 'Tasks removed. Back up your settings and recordings, then delete the extracted folder to remove the files.'
    }
    'Status' {
        foreach ($spec in $tasks) {
            $task = Owned-Task $spec
            [PSCustomObject]@{ Name=$spec.Name; State=$(if ($task) { $task.State } else {'Not installed'}) }
        }
    }
    'Login' {
        $python = Join-Path $root 'apps\bili-dynamic\.runtime\Scripts\python.exe'
        if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
            throw 'Run Install-MonitorSuite.cmd or Start-MonitorSuite.cmd first, then retry Login-Bilibili.cmd.'
        }
        $env:PYTHONUTF8 = '1'
        Invoke-Checked $python @((Join-Path $root 'tools\login_bilibili_qr.py'), '--interactive')
    }
}
