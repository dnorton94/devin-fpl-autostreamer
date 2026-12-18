param(
    [switch]$Public,
    [int]$Port = 8080
)

$ErrorActionPreference = 'Stop'
$env:PORT = "$Port"
$projectDir = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location -LiteralPath $projectDir

$python = Get-Command python -ErrorAction Stop
$server = Start-Process -FilePath $python.Source -ArgumentList 'stream.py' -WorkingDirectory $projectDir -PassThru -NoNewWindow

try {
    Write-Host "Local stream: http://localhost:$Port"
    if ($Public) {
        $cloudflared = Get-Command cloudflared -ErrorAction Stop
        & $cloudflared.Source tunnel --no-autoupdate --url "http://localhost:$Port"
    } else {
        Wait-Process -Id $server.Id
    }
}
finally {
    if (-not $server.HasExited) { Stop-Process -Id $server.Id }
}
