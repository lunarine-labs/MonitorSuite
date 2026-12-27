#Requires -Version 5.1
$ErrorActionPreference = 'Stop'
$checker = Join-Path $PSScriptRoot '..\runtime\check_monitors.ps1'
$errors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile($checker,[ref]$null,[ref]$errors)
if ($errors) { throw ($errors | Out-String) }
# Only load the two read-only functions. Do not inspect or repair the user's tasks.
foreach ($fn in $ast.FindAll({ param($n)
    $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and
    $n.Name -in 'Get-TargetWarnings','Get-AgeFromEpoch'
}, $true)) {
    Invoke-Expression $fn.Extent.Text
}
$now = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds()
$dynamic = '{"login_state":{"ok":true},"fetch_failures":2,"targets":{"a":{"ok":false,"error_type":"risk_control"},"b":null}}' | ConvertFrom-Json
$warnings = @(Get-TargetWarnings 'bili_dynamic' $dynamic 1800)
if ($warnings.Count -ne 2 -or $warnings[0] -notmatch '平台风控.*登录检查正常') { throw "Dynamic limits: $warnings" }
$dynamic.login_state.ok = $null
if ((Get-TargetWarnings 'bili_dynamic' $dynamic 1800) -match '登录检查正常') { throw 'Unknown login' }
$dynamic = '{"targets":{"a":{"ok":true}}}' | ConvertFrom-Json
if (Get-TargetWarnings 'bili_dynamic' $dynamic 1800) { throw 'Dynamic not cleared' }
$live = '{"rooms":[1,2],"room_states":{"1":{"status":"ROUND","checked_at_ts":1}},"recording_disk":{"low":true}}' | ConvertFrom-Json
if (@(Get-TargetWarnings 'bili_live' $live 700).Count -ne 3) { throw 'Missing, stale and low-disk states required' }
$live.room_states.'1'.checked_at_ts = $now
$live.rooms = @(1)
$live.recording_disk.low = $false
if (Get-TargetWarnings 'bili_live' $live 700) { throw 'Round is normal' }
$dy = '{"monitoring_count":2,"room_probes":{"a":{"failures":5,"last_success_ts":0},"b":{"last_media_ts":0}}}' | ConvertFrom-Json
$dy.room_probes.b.last_media_ts = $now
$dy.room_probes.a.last_success_ts = $now
if (!(Get-TargetWarnings 'douyin_live' $dy 900)) { throw 'Room failures hidden by another room' }
$dy.room_probes.a.failures = 0
if (Get-TargetWarnings 'douyin_live' $dy 900) { throw 'Healthy rooms' }
$dy.room_probes.a.last_success_ts = $now - 901
if (!(Get-TargetWarnings 'douyin_live' $dy 900)) { throw 'Stale room' }
$dy.room_probes.a.last_success_ts = $now
$dy.monitoring_count = 3
if (!(Get-TargetWarnings 'douyin_live' $dy 900)) { throw 'Missing target' }
Write-Output 'Per-target diagnostic checks OK'
