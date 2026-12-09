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

function Invoke-Suite([string] $Directory, [string] $Interpreter, [string[]] $Arguments) {
    Push-Location -LiteralPath $Directory
    try {
        & $Interpreter @Arguments
    } finally {
        Pop-Location
    }
}

ffmpeg -version | Select-Object -First 1
ffprobe -version | Select-Object -First 1

$dynamic = New-TestPython (Join-Path $env:RUNNER_TEMP 'bili-dynamic-venv') @(
    'apps/bili-dynamic/requirements.txt',
    'apps/bili-dynamic/requirements-dev.txt'
)
Invoke-Suite 'apps/bili-dynamic' $dynamic @('-m', 'pytest', '-q', 'tests')

$discover = @('-m', 'unittest', 'discover', '-v')
foreach ($suite in @('shared', 'tools')) {
    & $dynamic @discover -s $suite
}

# The Edge launcher expects the Bilibili runtime at this path after installation.
# Reproduce that layout in the clean checkout without running the installer.
$biliRuntime = Join-Path (Get-Location) 'apps/bili-live/.runtime'
if (Test-Path -LiteralPath $biliRuntime) { throw 'Expected a clean Bilibili runtime directory' }
$biliLive = New-TestPython $biliRuntime @('apps/bili-live/requirements.txt')
Invoke-Suite 'apps/bili-live' $biliLive $discover
& $biliLive @discover -s 'extensions/edge-live-guard'

foreach ($component in @('douyin-recorder', 'twitch-live')) {
    $directory = "apps/$component"
    $interpreter = New-TestPython (Join-Path $env:RUNNER_TEMP "$component-venv") @("$directory/requirements.txt")
    Invoke-Suite $directory $interpreter $discover
    if ($component -eq 'douyin-recorder') {
        Invoke-Suite $directory $interpreter ($discover + @('-s', 'tests'))
    }
}
