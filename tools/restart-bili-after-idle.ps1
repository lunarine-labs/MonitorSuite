param(
    [string]$TaskName = 'BiliLiveMonitor_MonitorSuiteCommunity',
    [string]$HeartbeatPath = "$env:APPDATA\monitorsuite_community_bili_live\heartbeat.json",
    [int]$PollSeconds = 20,
    [int]$RequiredIdleChecks = 3
)

$ErrorActionPreference = 'Stop'
$idleChecks = 0

while ($true) {
    $healthySnapshot = $false
    $hasLiveRoom = $true
    try {
        $snapshot = Get-Content -LiteralPath $HeartbeatPath -Raw | ConvertFrom-Json
        $age = [DateTimeOffset]::Now.ToUnixTimeSeconds() - [double]$snapshot.last_check_ts
        $healthySnapshot = $age -ge 0 -and $age -le 180
        $hasLiveRoom = @($snapshot.room_states.PSObject.Properties | Where-Object {
            $_.Value.active -eq $true
        }).Count -gt 0
    } catch {
        $healthySnapshot = $false
        $hasLiveRoom = $true
    }

    $hasRecorder = @(Get-CimInstance Win32_Process | Where-Object {
        $_.Name -eq 'ffmpeg.exe' -and $_.CommandLine -like '*B站直播录像*'
    }).Count -gt 0

    if ($healthySnapshot -and -not $hasLiveRoom -and -not $hasRecorder) {
        $idleChecks++
    } else {
        $idleChecks = 0
    }

    if ($idleChecks -ge $RequiredIdleChecks) {
        Stop-ScheduledTask -TaskName $TaskName
        Start-Sleep -Seconds 2
        Start-ScheduledTask -TaskName $TaskName
        break
    }
    Start-Sleep -Seconds ([Math]::Max(10, $PollSeconds))
}
