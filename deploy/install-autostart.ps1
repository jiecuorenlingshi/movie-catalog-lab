# Install (or remove) a per-user logon entry that starts the movie_catalog_lab proxy.
# Uses the Startup folder, so no administrator rights are needed.
#   powershell -ExecutionPolicy Bypass -File deploy\install-autostart.ps1
#   powershell -ExecutionPolicy Bypass -File deploy\install-autostart.ps1 -Remove

param([switch]$Remove)

$ErrorActionPreference = "Stop"
$source = Join-Path $PSScriptRoot "autostart.cmd"
$startup = [Environment]::GetFolderPath("Startup")
$target = Join-Path $startup "movie_catalog_lab.cmd"

if ($Remove) {
    if (Test-Path $target) { Remove-Item $target -Force; Write-Host "removed: $target" }
    else { Write-Host "not installed: $target" }
    return
}

if (-not (Test-Path $source)) { throw "missing: $source" }
Copy-Item $source $target -Force
Write-Host "installed logon entry: $target"
Write-Host "it runs deploy\autostart.cmd -> scripts\start_proxy.py --no-browser"
Write-Host "remove it later with: powershell -ExecutionPolicy Bypass -File deploy\install-autostart.ps1 -Remove"
