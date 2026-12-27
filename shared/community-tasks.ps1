#Requires -Version 5.1
# The installer, maintenance tool and control agent must identify the same installation.
function Get-CommunityTaskArguments([string]$Root, [string]$ScriptPath, [string]$Runtime) {
    '-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File "{0}" -Target "{1}" -Runtime "{2}"' -f (Join-Path $Root 'windows\Run-Task.ps1'), $ScriptPath, $Runtime
}

function Assert-CommunityTask($Task, [string]$Root, [string]$ScriptPath, [string]$Runtime) {
    $expected = Get-CommunityTaskArguments $Root $ScriptPath $Runtime
    $shell = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
    if (-not $Task -or $Task.Actions.Count -ne 1 -or $Task.Actions[0].WorkingDirectory -ne $Root -or
        $Task.Actions[0].Execute -ne $shell -or $Task.Actions[0].Arguments -ne $expected) {
        throw "Task does not belong to this installation: $ScriptPath"
    }
}

function Get-CommunityProcesses([object[]]$Rows, [string]$ScriptPath, [string]$RuntimeDirectory, [string]$NodePath) {
    # Match the program argument itself, not an arbitrary substring in an unrelated command.
    $target = [regex]::Escape([IO.Path]::GetFullPath($ScriptPath))
    $flags = if ($NodePath) { '(?:(?:"--env-file-if-exists=\.env"|--env-file-if-exists=\.env)\s+)?' } else { '(?:-B\s+)?' }
    $pattern = '^\s*(?:"[^"]+"|[^\s"]+)\s+' + $flags + '(?:"' + $target + '"|' + $target + ')(?:\s|$)'
    $matchesScript = @($Rows | Where-Object { $_ -and $_.ExecutablePath -and $_.CommandLine -match $pattern })
    if ($NodePath) {
        return $matchesScript | Where-Object { $_.ExecutablePath -eq $NodePath }
    }

    # On Windows a venv may start a base interpreter. The heartbeat belongs to
    # the child. Its parent must itself be our launcher for exactly this script.
    $executables = @((Join-Path $RuntimeDirectory 'python.exe'), (Join-Path $RuntimeDirectory 'pythonw.exe'))
    $launchers = @{}
    foreach ($row in $matchesScript) {
        if ($row.ExecutablePath -in $executables) {
            $launchers[[int]$row.ProcessId] = $row
            $row
        }
    }
    foreach ($row in $matchesScript) {
        $launcher = $launchers[[int]$row.ParentProcessId]
        if ($launcher -and $row.ExecutablePath -notin $executables -and
            [IO.Path]::GetFileName($row.ExecutablePath) -eq [IO.Path]::GetFileName($launcher.ExecutablePath) -and
            $row.CreationDate -ge $launcher.CreationDate) { $row }
    }
}

function Get-CommunityPythonRows {
    Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='pythonw.exe'" -ErrorAction Stop
}

function Stop-CommunityProcess($Process, [switch]$Tree) {
    # A stopped task may already have released the PID.
    $id = [int]$Process.ProcessId
    $current = Get-CimInstance Win32_Process -Filter "ProcessId = $id" -ErrorAction Stop
    if (-not $current -or $current.CreationDate -ne $Process.CreationDate -or
        $current.ExecutablePath -ne $Process.ExecutablePath -or $current.CommandLine -ne $Process.CommandLine) { return }
    $worker = Get-Process -Id $id -ErrorAction SilentlyContinue
    if (-not $worker) { return }
    try {
        # Keep a process handle across the final identity check and termination.
        $null = $worker.Handle
        if ([math]::Abs(($worker.StartTime - $Process.CreationDate).TotalMilliseconds) -gt 1) { return }
        if ($Tree) {
            $result = Start-Process -FilePath 'taskkill.exe' -ArgumentList @('/PID', $id, '/T', '/F') -WindowStyle Hidden -Wait -PassThru
            if ($result.ExitCode -ne 0 -and -not $worker.HasExited) { throw "Process $id did not exit." }
        } else {
            Stop-Process -InputObject $worker -Force -ErrorAction Stop
        }
    } catch {
        if (-not $worker.HasExited) { throw }
    } finally { $worker.Dispose() }
}
