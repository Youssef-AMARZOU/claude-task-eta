# Shows the strip, or with -Bar the floating bar, with a simulated download. Nothing is downloaded.
param([ValidateRange(5, 3600)][int]$Seconds = 90, [switch]$Bar, [switch]$Simulate)
$ErrorActionPreference = 'Stop'

if (-not $Simulate) {
    if (-not (Get-Command claude-task-eta -ErrorAction SilentlyContinue)) {
        throw 'claude-task-eta was not found. Run install-tool.ps1 first.'
    }
    $shell = (Get-Process -Id $PID).Path
    $where = if ($Bar) { 'look at the small bar near the bottom of the screen' } else { 'look above the prompt on https://claude.ai' }
    $options = @(if ($Bar) { '--bar' })
    Write-Host "Demo for $Seconds seconds: $where. Ctrl+C stops it."
    & claude-task-eta run @options --title 'Demo download' --steps 'Download|Check' -- `
        $shell -NoProfile -ExecutionPolicy Bypass -File $PSCommandPath -Seconds $Seconds -Simulate
    exit $LASTEXITCODE
}

# The part that runs inside `claude-task-eta run`: lines as aria2c prints them.
$total = 24 * $Seconds
$culture = [Globalization.CultureInfo]::InvariantCulture
foreach ($i in 1..$Seconds) {
    $line = [string]::Format($culture, '[#c30b27 {0}MiB/{1}MiB({2}%) CN:8 DL:24MiB ETA:{3}s]',
        24 * $i, $total, [math]::Floor(100 * $i / $Seconds), $Seconds - $i)
    [Console]::Out.WriteLine($line)
    [Console]::Out.Flush()
    Start-Sleep -Seconds 1
}
& claude-task-eta step 2
Start-Sleep -Seconds 5
[Console]::Out.WriteLine('Check finished')
