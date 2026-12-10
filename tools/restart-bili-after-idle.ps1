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

    $guard = Join-Path $PSScriptRoot '..\shared\check-recording-idle.ps1'
    $recordingIdle = $false
    if ($healthySnapshot -and -not $hasLiveRoom) {
        & powershell.exe -NoProfile -File $guard -Scope bili_live -BiliHeartbeatPath $HeartbeatPath -InspectProcesses
        $recordingIdle = $LASTEXITCODE -eq 0
    }
    if ($recordingIdle) {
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
