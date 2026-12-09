#Requires -Version 5.1
param([Parameter(Mandatory)][string]$Target, [Parameter(Mandatory)][string]$Runtime)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$state = Join-Path $root 'var\windows'
$config = Get-Content -LiteralPath (Join-Path $state 'runtime.json') -Raw -Encoding UTF8 | ConvertFrom-Json
if ($config.root -ne $root) { throw 'Installation directory mismatch.' }
$targetPath = [IO.Path]::GetFullPath($Target)
if (-not $targetPath.StartsWith($root + '\', [StringComparison]::OrdinalIgnoreCase)) { throw 'Invalid task entrypoint.' }
$app = Split-Path -Parent $targetPath
$exe = if ($Runtime -eq 'node') { $config.node } else { Join-Path $root "apps\$Runtime\.runtime\Scripts\python.exe" }
$env:Path = @((Split-Path -Parent $config.node), (Split-Path -Parent $config.ffmpeg),
    (Split-Path -Parent $config.ffprobe), (Split-Path -Parent $exe), $env:Path) -join ';'
$env:PYTHONUTF8 = '1'
$env:PYTHONUNBUFFERED = '1'
$argsForTarget = @($targetPath)
if ($Runtime -eq 'node') {
    $app = Join-Path $root 'dashboard'
    if ([IO.Path]::GetFileName($targetPath) -eq 'hub-supervisor.mjs') {
        $argsForTarget = @('--env-file-if-exists=.env', $targetPath)
    }
}
Set-Location -LiteralPath $app
$logBase = Join-Path $state ([IO.Path]::GetFileNameWithoutExtension($targetPath))
$stdout = "$logBase.log"
$stderr = "$logBase.error.log"
foreach ($log in @($stdout, $stderr)) {
    if (Test-Path -LiteralPath $log) { Move-Item -LiteralPath $log -Destination "$log.previous" -Force }
}
$quoted = @($argsForTarget | ForEach-Object { '"' + $_ + '"' })
$process = Start-Process -FilePath $exe -ArgumentList $quoted -WorkingDirectory $app -WindowStyle Hidden -RedirectStandardOutput $stdout -RedirectStandardError $stderr -Wait -PassThru
exit $process.ExitCode
