# Prepares the browser extension in %LOCALAPPDATA%\claude-task-eta\extension.
# No administrator rights needed. Run it again after each update.
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$source = Join-Path $root 'extension'
$version = (Get-Content (Join-Path $source 'manifest.json') -Raw | ConvertFrom-Json).version

# 1. The command itself, in the same version as this copy.
& (Join-Path $PSScriptRoot 'install-tool.ps1')

# 2. The extension's files, in a folder that stays put.
$dest = Join-Path (Join-Path $env:LOCALAPPDATA 'claude-task-eta') 'extension'
New-Item -ItemType Directory -Force $dest | Out-Null
if ((Get-Item $dest).Attributes -band [IO.FileAttributes]::ReparsePoint) { throw "$dest is a link: refusing to use it." }
foreach ($name in 'manifest.json', 'worker.js', 'format.js', 'content.js') {
    Copy-Item (Join-Path $source $name) (Join-Path $dest $name) -Force
}

# 3. Its token, which is never displayed.
$file = Join-Path $dest 'token.json'
& claude-task-eta token --write-extension-file --dest $dest | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'The token could not be written.' }
$token = "$(& claude-task-eta token --show)".Trim()
if (-not (Test-Path $file) -or (Get-Content $file -Raw | ConvertFrom-Json).token -ne $token) {
    # Python from the Microsoft Store writes to a private copy of this folder, which the browser cannot see.
    [IO.File]::WriteAllText($file, (@{ port = 8766; token = $token } | ConvertTo-Json -Compress))
}

try { Set-Clipboard $dest; $copied = ' (copied: paste it)' } catch { $copied = '' }
Write-Host ''
Write-Host "Extension $version is ready. In Chrome or Edge, once:"
Write-Host '  1. Open chrome://extensions or edge://extensions'
Write-Host '  2. Turn on "Developer mode"'
Write-Host '  3. Click "Load unpacked" and choose this folder' -NoNewline
Write-Host "${copied}:"
Write-Host "     $dest"
Write-Host '  4. Open or reload https://claude.ai'
Write-Host 'After an update, click the reload arrow of the extension instead, then reload claude.ai.'
