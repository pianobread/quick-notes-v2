# Builds the web editor bundle and the native host, and puts both where the app looks.
#   resources\web\                        the Ketcher page (from webui\dist)
#   resources\native\webhost\               the host (QuickNotes.WebHost.exe and its libraries)
# Needs: Node 20+ (npm), the .NET 8 SDK. Run from the repo root.
$ErrorActionPreference = "Stop"

Push-Location webui
npm ci
npm run build
Pop-Location

if (Test-Path resources\web) { Remove-Item resources\web -Recurse -Force }
Copy-Item webui\dist resources\web -Recurse

dotnet publish native\webhost\src\WebHost.Windows -c Release -o native\webhost\out
if (Test-Path resources\native\webhost) { Remove-Item resources\native\webhost -Recurse -Force }
Copy-Item native\webhost\out resources\native\webhost -Recurse
Remove-Item resources\native\QuickNotes.WebHost.exe -ErrorAction SilentlyContinue   # a pre-split single-file build
Write-Host "Done. Try: python -m webhost.demo"
