<#
  Builds the Quick Notes RaTeX bridge DLL from the forked ratex crates.

    powershell -ExecutionPolicy Bypass -File native\ratex_bridge\build_windows.ps1
    ... -SkipTests          # skip cargo test and the layout JSON check
    ... -Target x86_64-pc-windows-msvc   # default

  Steps: (1) make sure rustc 1.97.0 is available (rust-toolchain.toml pins it,
  rustup installs it on first use), (2) vendor + patch ratex-parser /
  ratex-layout, (3) cargo test, (4) cargo build --release, (5) validate the
  layout JSON for the sample equations, (6) copy the DLL to
  resources\native\quick_notes_ratex_bridge.dll (keeping a .bak of the old one).

  Prerequisites: rustup (https://rustup.rs), the MSVC build tools
  ("Desktop development with C++" workload), git, Python 3.
#>
param(
    [switch]$SkipTests,
    [string]$Target = "x86_64-pc-windows-msvc"
)
$ErrorActionPreference = "Stop"
$Here = Split-Path -Parent $MyInvocation.MyCommand.Path
$Root = Resolve-Path (Join-Path $Here "..\..")
Set-Location $Here

function Need($cmd, $hint) {
    if (-not (Get-Command $cmd -ErrorAction SilentlyContinue)) { throw "'$cmd' not found. $hint" }
}
Need rustup "Install Rust from https://rustup.rs"
Need cargo  "Install Rust from https://rustup.rs"
Need git    "Install Git for Windows"
Need python "Install Python 3"

Write-Host "== toolchain" -ForegroundColor Cyan
rustup toolchain install 1.97.0 --profile minimal --target $Target
rustc +1.97.0 --version

Write-Host "== vendor + patch ratex-parser / ratex-layout" -ForegroundColor Cyan
python vendor_ratex.py

if (-not $SkipTests) {
    Write-Host "== cargo test (bridge + patched crates)" -ForegroundColor Cyan
    cargo +1.97.0 test --release --target $Target -p quick-notes-ratex-bridge -p ratex-parser -p ratex-layout
    if ($LASTEXITCODE -ne 0) { throw "cargo test failed" }
}

Write-Host "== cargo build --release" -ForegroundColor Cyan
cargo +1.97.0 build --release --target $Target
if ($LASTEXITCODE -ne 0) { throw "cargo build failed" }
$OutDir = Join-Path $Here "target\$Target\release"
$Dll = Join-Path $OutDir "quick_notes_ratex_bridge.dll"
if (-not (Test-Path $Dll)) { throw "DLL not produced: $Dll" }

if (-not $SkipTests) {
    Write-Host "== layout JSON sanity check" -ForegroundColor Cyan
    & (Join-Path $OutDir "layout_dump.exe") | python tools\check_layout_json.py
    if ($LASTEXITCODE -ne 0) { throw "layout JSON validation failed" }
}

$Dest = Join-Path $Root "resources\native\quick_notes_ratex_bridge.dll"
New-Item -ItemType Directory -Force (Split-Path $Dest) | Out-Null
if (Test-Path $Dest) { Copy-Item $Dest "$Dest.bak" -Force }
Copy-Item $Dll $Dest -Force
Write-Host "== installed $Dest" -ForegroundColor Green
Write-Host "Paste back the output of:  $OutDir\layout_dump.exe --tree"
