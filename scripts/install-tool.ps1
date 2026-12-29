# Installs or updates claude-task-eta from this copy, with uv.
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$version = (Get-Content (Join-Path $root 'extension/manifest.json') -Raw | ConvertFrom-Json).version

$uv = Get-Command uv -ErrorAction SilentlyContinue
if ($uv -and -not ((& uv tool list) -match "^claude-task-eta v$([regex]::Escape($version))$")) {
    # Windows cannot replace the tool while its hidden server, bar or hook runs.
    Get-CimInstance Win32_Process -Filter "Name LIKE 'python%' OR Name = 'claude-task-eta-hook.exe'" |
        Where-Object { $_.CommandLine -match '-m claude_task_eta (serve|bar)\b|claude-task-eta-hook' } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    Start-Sleep -Milliseconds 500
    & uv tool install --force $root
    if ($LASTEXITCODE -ne 0) { throw 'The install failed. Stop any claude-task-eta still running, then try again.' }
}
if (-not (Get-Command claude-task-eta -ErrorAction SilentlyContinue)) {
    throw "claude-task-eta was not found. Install it, open a new window and try again: uv tool install `"$root`""
}
Write-Host "claude-task-eta $version is installed."
