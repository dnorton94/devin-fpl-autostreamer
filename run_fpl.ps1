param(
    [switch]$GoLive,
    [string]$Title = 'AI manages my FPL team LIVE | Team news, transfers & picks'
)
$ErrorActionPreference = 'Stop'
$projectDir = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location -LiteralPath $projectDir

$env:STREAM_TITLE = $Title
$env:AUTO_NARRATE = '0'
$env:RTMP_URL = ''

if ($GoLive) {
    $env:RTMP_URL = & python restream.py prepare --title $Title
    if ($LASTEXITCODE -ne 0) { throw 'Restream preparation failed' }
    if ($env:TWITCH_ACCESS_TOKEN -and $env:TWITCH_CLIENT_ID) {
        & python twitch.py $Title
    }
}

$chromePath = if ($env:CHROME_PATH) { $env:CHROME_PATH } else { 'C:\Program Files\Google\Chrome\Application\chrome.exe' }
New-Item -ItemType Directory -Force -Path '.\state\chrome-profile' | Out-Null
$chrome = Start-Process -FilePath $chromePath -ArgumentList '--remote-debugging-port=29229','--user-data-dir=state/chrome-profile','http://localhost:8080/research.html' -WorkingDirectory $projectDir -PassThru
$stream = Start-Process -FilePath (Get-Command python).Source -ArgumentList 'stream.py' -WorkingDirectory $projectDir -PassThru -WindowStyle Hidden
$chat = $null
if ($env:TWITCH_CHANNEL) {
    $chat = Start-Process -FilePath (Get-Command python).Source -ArgumentList 'twitch_chat.py', $env:TWITCH_CHANNEL -WorkingDirectory $projectDir -PassThru -WindowStyle Hidden
}

try {
    Start-Sleep -Seconds 6
    & python fpl_engine.py
} finally {
    if ($chat -and -not $chat.HasExited) { Stop-Process -Id $chat.Id }
    if (-not $stream.HasExited) { Stop-Process -Id $stream.Id }
    if (-not $chrome.HasExited) { Stop-Process -Id $chrome.Id }
}
