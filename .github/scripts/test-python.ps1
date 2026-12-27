$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true

function New-TestPython([string] $Directory, [string[]] $Requirements) {
    python -m venv $Directory | Out-Host
    $interpreter = Join-Path $Directory 'Scripts/python.exe'
    $install = @('-m', 'pip', 'install')
    foreach ($file in $Requirements) {
        $install += @('-r', $file)
    }
    & $interpreter @install | Out-Host
    & $interpreter -m pip check | Out-Host
    return $interpreter
}

ffmpeg -version | Select-Object -First 1
ffprobe -version | Select-Object -First 1

$dynamic = New-TestPython (Join-Path $env:RUNNER_TEMP 'bili-dynamic-venv') @(
    'apps/bili-dynamic/requirements.txt',
    'apps/bili-dynamic/requirements-dev.txt'
)
foreach ($suite in @('bili-dynamic', 'shared', 'tools')) {
    & $dynamic tools/run_offline_tests.py $suite
}

# The Edge launcher expects the Bilibili runtime at this path after installation.
# Reproduce that layout in the clean checkout without running the installer.
$biliRuntime = Join-Path (Get-Location) 'apps/bili-live/.runtime'
if (Test-Path -LiteralPath $biliRuntime) { throw 'Expected a clean Bilibili runtime directory' }
$biliLive = New-TestPython $biliRuntime @('apps/bili-live/requirements.txt')
& $biliLive tools/run_offline_tests.py bili-live
& $biliLive tools/run_offline_tests.py edge

foreach ($component in @('douyin-recorder', 'twitch-live')) {
    $directory = "apps/$component"
    $interpreter = New-TestPython (Join-Path $env:RUNNER_TEMP "$component-venv") @("$directory/requirements.txt")
    & $interpreter tools/run_offline_tests.py $component
    if ($component -eq 'douyin-recorder') {
        & $interpreter tools/run_offline_tests.py douyin-recorder-tests
    }
}

foreach ($test in @('windows/test-community-tasks.ps1', 'dashboard/tests/target-warnings.test.ps1')) {
    powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File $test
}
