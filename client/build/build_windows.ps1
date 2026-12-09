# Build the Windows package of the taxsoma desktop client (run on Windows, PowerShell).
#
#   $env:ERIC_DIR = "C:\path\to\ERiC-Windows-x86_64"     # unpacked ERiC for Windows (dll + plugins)
#   $env:ERIC_HERSTELLER_ID = "<id>"                      # optional: without it the package only checks
#   powershell -ExecutionPolicy Bypass -File build_windows.ps1 [-Python C:\...\python.exe]
#
# Result: dist\taxsoma\taxsoma.exe (folder with Python runtime, pywebview, ERiC, UI).
# The target computer needs no Python; the window uses Edge WebView2 (part of Windows 10/11).
# ERiC may only be passed on together with the product (ERiC licence), never on its own.
param([string]$Python = "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe")
$ErrorActionPreference = "Stop"
$client = Split-Path -Parent $PSScriptRoot
$api = Join-Path (Split-Path -Parent $client) "elster_api"
if (-not $env:ERIC_DIR -or -not (Test-Path (Join-Path $env:ERIC_DIR "ericapi.dll"))) {
    throw "ERIC_DIR must point at an unpacked ERiC for Windows (with ericapi.dll)"
}
$work = Join-Path $env:TEMP "taxsoma-build"
Remove-Item -Recurse -Force $work -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force $work | Out-Null

$extra = @()
if ($env:ERIC_HERSTELLER_ID) {
    if ($env:ERIC_HERSTELLER_ID -notmatch '^\d+$') { throw "ERIC_HERSTELLER_ID must be digits" }
    Set-Content -NoNewline -Encoding ascii (Join-Path $work "hersteller_id.txt") $env:ERIC_HERSTELLER_ID
    $extra += @("--add-data", "$work\hersteller_id.txt;.")
} else {
    Write-Warning "no ERIC_HERSTELLER_ID: the package can check but not send"
}

Push-Location $client
try {
    & $Python -m PyInstaller --noconfirm --clean --windowed --name taxsoma `
        --distpath (Join-Path $client "dist") --workpath (Join-Path $work "pyi") --specpath $work `
        --paths $api `
        --hidden-import vast --hidden-import postfach --hidden-import otto_lib --hidden-import cert_pin --hidden-import mcp_server --hidden-import tax_calc --hidden-import scan_receiver --hidden-import segno --hidden-import updater --hidden-import vast_import --hidden-import kap_import --hidden-import netlog --collect-data pdfminer --hidden-import erbst_calc --hidden-import schenkung_xml --hidden-import nachricht --hidden-import postfach --hidden-import brm --hidden-import euer_xml --hidden-import datev_import --hidden-import est_xml --hidden-import est_calc --hidden-import est_prefill `
        --collect-submodules webview `
        --add-data "$client\ui;ui" `
        --add-data "$api\static\datenschutz-steuerverwaltung.txt;ui" `
        --add-data "$api\euer_felder_2025.json;." `
        --add-data "$($env:ERIC_DIR);eric" `
        @extra `
        taxsoma_client.py
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed ($LASTEXITCODE)" }
} finally { Pop-Location }
Remove-Item -Recurse -Force $work -ErrorAction SilentlyContinue
$dist = Join-Path $client "dist\taxsoma"
Copy-Item (Join-Path $PSScriptRoot "LIESMICH.txt") $dist
Copy-Item (Join-Path $PSScriptRoot "taxsoma-cli.cmd") $dist   # command line (cli.py)
# a windowed exe does not block the shell: wait explicitly and fail the build on a bad selftest
$st = Start-Process (Join-Path $dist "taxsoma.exe") -ArgumentList "--selftest" -Wait -PassThru
Get-Content (Join-Path $env:APPDATA "taxsoma\selftest.json")
if ($st.ExitCode -ne 0) { throw "selftest failed (exit $($st.ExitCode))" }
$ver = (Select-String -Path (Join-Path $client "taxsoma_client.py") -Pattern '^APP_VERSION = "([^"]+)"').Matches[0].Groups[1].Value
$zip = Join-Path $client "dist\taxsoma-$ver-windows-x64.zip"
Remove-Item $zip -ErrorAction SilentlyContinue
Compress-Archive -Path $dist -DestinationPath $zip -CompressionLevel Optimal
Write-Host "built: $dist"
Write-Host "zip:   $zip ($([math]::Round((Get-Item $zip).Length / 1MB, 1)) MB)"
