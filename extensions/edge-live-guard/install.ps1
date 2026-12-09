param([string]$ExtensionId)
$ErrorActionPreference = 'Stop'
if (-not $ExtensionId) { $ExtensionId = Read-Host 'Paste the Edge extension ID' }
if ($ExtensionId -notmatch '^[a-p]{32}$') { throw 'Invalid extension ID' }
$manifestPath = Join-Path $PSScriptRoot 'native-host.json'
$manifest = @{
    name = 'com.monitorsuite.community_live_guard'
    description = 'MonitorSuite live room presence'
    path = (Join-Path $PSScriptRoot 'native-host.cmd')
    type = 'stdio'
    allowed_origins = @("chrome-extension://$ExtensionId/")
}
[IO.File]::WriteAllText($manifestPath, ($manifest | ConvertTo-Json), [Text.UTF8Encoding]::new($false))
$key = 'HKCU:\Software\Microsoft\Edge\NativeMessagingHosts\com.monitorsuite.community_live_guard'
New-Item -Path $key -Force | Out-Null
Set-Item -Path $key -Value $manifestPath
Write-Host 'Installed. Open the extension and click sync.'
