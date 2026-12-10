#Requires -Version 5.1
[CmdletBinding()]
param(
    [ValidateSet('all', 'bili_live', 'douyin_live')]
    [string]$Scope = 'all',
    [string]$DouyinHealthPath = '',
    [string]$BiliHeartbeatPath = '',
    [switch]$InspectProcesses,
    [switch]$Json
)

[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$suiteRoot = Split-Path -Parent $PSScriptRoot
$inspectProcesses = $InspectProcesses.IsPresent -or (-not $DouyinHealthPath -and -not $BiliHeartbeatPath)
if (-not $DouyinHealthPath) {
    $DouyinHealthPath = Join-Path $suiteRoot 'apps\douyin-recorder\logs\dlr_health.json'
}
if (-not $BiliHeartbeatPath) {
    $roamingData = [Environment]::GetFolderPath('ApplicationData')
    $BiliHeartbeatPath = Join-Path $roamingData 'monitorsuite_community_bili_live\heartbeat.json'
}

$recordings = [System.Collections.Generic.List[object]]::new()
$warnings = [System.Collections.Generic.List[string]]::new()

function Read-StateFile {
    param(
        [Parameter(Mandatory)][string]$Path,
        [Parameter(Mandatory)][string]$Label,
        [Parameter(Mandatory)][string]$TimestampField,
        [Parameter(Mandatory)][int]$StaleSeconds
    )
    if (-not (Test-Path -LiteralPath $Path)) {
        $warnings.Add("$Label 状态文件尚不存在")
        return $null
    }
    try {
        $state = Get-Content -LiteralPath $Path -Raw -Encoding UTF8 | ConvertFrom-Json
        $timestamp = if ($null -ne $state) { $state.PSObject.Properties[$TimestampField] }
        $age = if ($null -ne $timestamp) { [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds() / 1000.0 - [double]$timestamp.Value }
        if ($null -eq $age -or $age -lt -5 -or $age -gt $StaleSeconds -or
            $null -eq $state.PSObject.Properties['room_states'] -or $null -eq $state.room_states) {
            $warnings.Add("$Label 状态已过期或不完整")
        }
        return $state
    }
    catch {
        $warnings.Add("无法读取$Label 录制状态")
        return $null
    }
}

if ($Scope -in @('all', 'douyin_live')) {
    $health = Read-StateFile -Path $DouyinHealthPath -Label '抖音' -TimestampField 'last_heartbeat_ts' -StaleSeconds 180
    if ($null -ne $health) {
        $reportedCount = 0
        if ($null -ne $health.PSObject.Properties['recording_count']) {
            $reportedCount = [int]$health.recording_count
        }
        $roomCount = 0
        if ($null -ne $health.PSObject.Properties['room_states'] -and $null -ne $health.room_states) {
            foreach ($property in $health.room_states.PSObject.Properties) {
                $room = $property.Value
                $hasRecording = $null -ne $room -and $null -ne $room.PSObject.Properties['recording']
                if ($hasRecording -and [bool]$room.recording) {
                    $roomCount += 1
                    $hasAnchor = $null -ne $room.PSObject.Properties['anchor_name']
                    $anchor = if ($hasAnchor -and $room.anchor_name) { [string]$room.anchor_name } else { '抖音主播' }
                    $recordings.Add([pscustomobject]@{
                        service = 'douyin_live'
                        id = [string]$property.Name
                        label = $anchor
                    })
                }
            }
        }
        if ($reportedCount -gt $roomCount) {
            for ($index = $roomCount; $index -lt $reportedCount; $index += 1) {
                $recordings.Add([pscustomobject]@{
                    service = 'douyin_live'
                    id = ''
                    label = '抖音录制任务'
                })
            }
        }
    }
}

if ($Scope -in @('all', 'bili_live')) {
    $heartbeat = Read-StateFile -Path $BiliHeartbeatPath -Label 'B站直播' -TimestampField 'last_check_ts' -StaleSeconds 700
    if ($null -ne $heartbeat -and
        $null -ne $heartbeat.PSObject.Properties['room_states'] -and
        $null -ne $heartbeat.room_states) {
        foreach ($property in $heartbeat.room_states.PSObject.Properties) {
            $room = $property.Value
            $hasActive = $null -ne $room -and $null -ne $room.PSObject.Properties['active']
            $hasRecording = $null -ne $room -and $null -ne $room.PSObject.Properties['recording']
            $starting = $null -ne $room -and $null -ne $room.PSObject.Properties['capture_start_pending'] -and [bool]$room.capture_start_pending
            if (($hasActive -and [bool]$room.active) -or ($hasRecording -and [bool]$room.recording) -or $starting) {
                $recordings.Add([pscustomobject]@{
                    service = 'bili_live'
                    id = [string]$property.Name
                    label = "B站房间 $($property.Name)"
                })
            }
        }
    }
}

if ($inspectProcesses -and $recordings.Count -eq 0) {
    try {
        $children = @(Get-CimInstance Win32_Process -Filter "Name = 'ffmpeg.exe'" -ErrorAction Stop)
        foreach ($child in $children) {
            $parent = Get-CimInstance Win32_Process -Filter "ProcessId = $($child.ParentProcessId)" -ErrorAction Stop
            if ($null -eq $parent) { continue }
            $command = [string]$parent.CommandLine
            if ($command.IndexOf($suiteRoot + '\', [StringComparison]::OrdinalIgnoreCase) -lt 0) { continue }
            $managed = if ($Scope -in @('all', 'douyin_live') -and $command -match '(?i)\bdouyin-recorder[\\/]start_headless\.py\b') {
                'douyin_live'
            } elseif ($Scope -in @('all', 'bili_live') -and $command -match '(?i)\bbili_live_monitor\.py\b') {
                'bili_live'
            }
            if ($managed) { $recordings.Add([pscustomobject]@{ service = $managed; id = ''; label = "监控 FFmpeg PID $($child.ProcessId)" }) }
        }
    } catch { $warnings.Add('无法核对本机录制进程') }
}

$active = $recordings.Count -gt 0
$unknown = $warnings.Count -gt 0
$labels = @($recordings | ForEach-Object { $_.label } | Select-Object -Unique)
$message = if ($active) {
    "正在录制或直播活跃：$($labels -join '、')。为保护录像，普通暂停/重启已取消；确实需要中断时请使用强制暂停。"
}
elseif ($unknown) {
    "录制状态无法确认：$($warnings -join '、')。普通暂停/重启已取消。"
}
else {
    '当前没有活动录制，可以执行普通暂停或重启。'
}

$result = [pscustomobject]@{
    ok = -not ($active -or $unknown)
    active = $active
    unknown = $unknown
    scope = $Scope
    message = $message
    recordings = @($recordings)
    warnings = @($warnings)
}

if ($Json) {
    $result | ConvertTo-Json -Depth 5 -Compress
}
else {
    Write-Output $message
}

if ($active) { exit 3 }
if ($unknown) { exit 4 }
exit 0
