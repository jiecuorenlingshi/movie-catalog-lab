# Elevate once to let other devices on the same LAN reach the proxy ports.
# Usage (as administrator): powershell -ExecutionPolicy Bypass -File deploy\open-firewall.ps1

$ErrorActionPreference = "Stop"
$log = Join-Path $PSScriptRoot "..\artifacts\firewall.log"
New-Item -ItemType Directory -Force -Path (Split-Path $log) | Out-Null
"[$(Get-Date -Format s)] opening ports 9443/8080" | Out-File $log -Encoding utf8

foreach ($spec in @(@("movie_catalog_lab https", 9443), @("movie_catalog_lab http", 8080))) {
    $name, $port = $spec
    netsh advfirewall firewall delete rule name="$name" | Out-Null
    netsh advfirewall firewall add rule name="$name" dir=in action=allow protocol=TCP localport=$port profile=any | Out-Null
    "added rule: $name ($port)" | Out-File $log -Append -Encoding utf8
}

"done" | Out-File $log -Append -Encoding utf8

