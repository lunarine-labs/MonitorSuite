#Requires -Version 5.1
# Synthetic input only. Do not call Task Scheduler or stop any processes.
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
. (Join-Path $root 'shared\community-tasks.ps1')
$fixture = Join-Path $env:TEMP 'Community 验证'
$scriptPath = Join-Path $fixture 'apps\bili-live\bili_live_monitor.py'
$bin = Join-Path $fixture 'apps\bili-live\.runtime\Scripts'
$exe = Join-Path $bin 'python.exe'
$hostExe = Join-Path $env:TEMP 'base\python.exe'
$shell = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
$argsForTask = Get-CommunityTaskArguments $fixture $scriptPath 'bili-live'
$action = [pscustomobject]@{ Execute=$shell; Arguments=$argsForTask; WorkingDirectory=$fixture }
$task = [pscustomobject]@{ Actions=@($action) }
Assert-CommunityTask $task $fixture $scriptPath 'bili-live'
foreach ($case in 'extra','target','shell','working','runtime','count') {
    $action.Arguments = $argsForTask
    $action.Execute = $shell
    $action.WorkingDirectory = $fixture
    $task.Actions = @($action)
    switch ($case) {
        extra { $action.Arguments += ' -Other' }
        target { $action.Arguments = $argsForTask.Replace($scriptPath,$scriptPath + '.old') }
        shell { $action.Execute = Join-Path $env:TEMP 'powershell.exe' }
        working { $action.WorkingDirectory = $env:TEMP }
        runtime { $action.Arguments = Get-CommunityTaskArguments $fixture $scriptPath 'other' }
        count { $task.Actions = @($action,$action) }
    }
    $refused = $false
    try { Assert-CommunityTask $task $fixture $scriptPath 'bili-live' } catch { $refused = $true }
    if (-not $refused) { throw "Invalid task was accepted: $case" }
}
function New-ProbeRow($id, $parent, $program, $entry, $seconds) {
    # Run-Task.ps1 expands the target before quoting it, including on
    # runners whose TEMP directory uses a Windows 8.3 alias.
    $entry = [IO.Path]::GetFullPath($entry)
    [pscustomobject]@{ProcessId=$id; ParentProcessId=$parent; ExecutablePath=$program
        CreationDate=([datetime]'2026-01-01').AddSeconds($seconds)
        CommandLine=('"{0}" "{1}"' -f $program,$entry)}
}
foreach ($missing in @($null,@())) {
    if (@(Get-CommunityProcesses -Rows $missing -ScriptPath $scriptPath -RuntimeDirectory $bin).Count) {
        throw 'No process was expected.'
    }
}
$node = Join-Path $fixture 'node.exe'
$hub = Join-Path $fixture 'dashboard\runtime\hub-supervisor.mjs'
$hubRow = New-ProbeRow 1 0 $node $hub 1
$hubRow.CommandLine = '"{0}" "--env-file-if-exists=.env" "{1}"' -f $node, [IO.Path]::GetFullPath($hub)
if (@(Get-CommunityProcesses -Rows @($hubRow) -ScriptPath $hub -NodePath $node).Count -ne 1) {
    throw 'Quoted Node launcher was not recognized.'
}
$rows = @(
    (New-ProbeRow 1 0 $exe $scriptPath 1)
    (New-ProbeRow 2 1 $hostExe $scriptPath 2)
    (New-ProbeRow 3 0 $exe "$scriptPath.old" 2)
    (New-ProbeRow 4 0 $hostExe $scriptPath 2)
    (New-ProbeRow 5 1 $hostExe $scriptPath 0)
    (New-ProbeRow 6 1 $hostExe "$scriptPath.old" 2)
    (New-ProbeRow 7 0 $exe 'other.py' 2)
)
$rows[-1].CommandLine += ' "' + $scriptPath + '"'
$valid = @(Get-CommunityProcesses -Rows $rows -RuntimeDirectory $bin -ScriptPath $scriptPath)
if (($valid.ProcessId -join ',') -ne '1,2') { throw 'Did not isolate the venv launcher and its worker.' }
$node = Join-Path $fixture 'node.exe'
$server = Join-Path $fixture 'dashboard\runtime\web-server.mjs'
$nodes = @((New-ProbeRow 8 0 $node $server 3), (New-ProbeRow 9 0 $node "$server.old" 3))
if ((Get-CommunityProcesses -Rows $nodes -ScriptPath $server -NodePath $node).ProcessId -ne 8) { throw 'Invalid Node process selection.' }

$script = Join-Path $root 'dashboard\runtime\restart-monitor-service.ps1'
$errors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile($script, [ref]$null, [ref]$errors)
if ($errors) { throw ($errors | Out-String) }
$fn = $ast.Find({param($item) $item -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $item.Name -eq 'Assert-ExpectedProcess'}, $true)
# Only evaluate this read-only function, never the restart command.
. ([scriptblock]::Create($fn.Extent.Text))
$ServiceId = 'bili_live'
$ExpectedBiliPid = 2
$ExpectedStartTicks = $rows[1].CreationDate.ToUniversalTime().Ticks
Assert-ExpectedProcess $valid
foreach ($change in 'pid','time') {
    if ($change -eq 'pid') { $ExpectedBiliPid = 99 }
    else { $ExpectedBiliPid = 2; $ExpectedStartTicks++ }
    $refused = $false
    try { Assert-ExpectedProcess $valid } catch { $refused = $true }
    if (-not $refused) { throw "Approved restart followed a different process: $change" }
}
Write-Output 'Community task and process identity checks passed.'

# Test the readiness probe without starting tasks or contacting a real installation.
& {
    $installer = Join-Path $root 'windows\MonitorSuite.ps1'
    $tree = [System.Management.Automation.Language.Parser]::ParseFile($installer, [ref]$null, [ref]$errors)
    if ($errors) { throw ($errors | Out-String) }
    $probe = $tree.Find({param($item) $item -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $item.Name -eq 'Test-LocalDashboard'}, $true)
    . ([scriptblock]::Create($probe.Extent.Text))
    $url = 'http://127.0.0.1:13000/'
    function Invoke-RestMethod {
        param([switch]$UseBasicParsing, $Uri, $TimeoutSec, $MaximumRedirection, $ErrorAction)
        if ($Uri -ne 'http://127.0.0.1:19527/api/health' -or $case -eq 'starting') { throw '503' }
        @{ ok=($case -ne 'unhealthy'); name=$(if ($case -eq 'other') { 'other' } else { 'LocalMonitorCenter' }) }
    }
    function Invoke-WebRequest {
        param([switch]$UseBasicParsing, $Uri, $TimeoutSec, $MaximumRedirection, $ErrorAction)
        if ($Uri -ne $url -or $case -eq 'web-down') { throw '503' }
        @{ StatusCode=200 }
    }
    foreach ($case in 'starting','other','unhealthy','web-down','ready') {
        if ((Test-LocalDashboard) -ne ($case -eq 'ready')) { throw "Incorrect dashboard readiness: $case" }
    }
}
Write-Output 'Community startup checks passed.'
