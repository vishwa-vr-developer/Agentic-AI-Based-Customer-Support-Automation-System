<#
.SYNOPSIS
  Copies a locally built pgvector (vector.dll + extension SQL/control files) into a
  PostgreSQL installation on Windows. Must be run from an ELEVATED PowerShell.

.DESCRIPTION
  Build first (from an "x64 Native Tools Command Prompt for VS"):
      set "PGROOT=C:\Program Files\PostgreSQL\18"
      git clone --branch v0.8.7 https://github.com/pgvector/pgvector.git
      cd pgvector
      nmake /F Makefile.win
  Then run this script with -SourceDir pointing at that pgvector folder.
  The script only copies files; it does not restart PostgreSQL (not needed) and does
  not touch any database.

.EXAMPLE
  .\install_pgvector_windows.ps1 -SourceDir "C:\build\pgvector"
#>
param(
    [Parameter(Mandatory = $true)][string]$SourceDir,
    [string]$PgRoot = "C:\Program Files\PostgreSQL\18"
)

$ErrorActionPreference = "Stop"

$principal = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw "Run this script from an elevated (Administrator) PowerShell."
}

$dll     = Join-Path $SourceDir "vector.dll"
$control = Join-Path $SourceDir "vector.control"
$sqlDir  = Join-Path $SourceDir "sql"
foreach ($required in @($dll, $control, $sqlDir, (Join-Path $PgRoot "bin\postgres.exe"))) {
    if (-not (Test-Path $required)) { throw "Missing required path: $required" }
}

$libDir = Join-Path $PgRoot "lib"
$extDir = Join-Path $PgRoot "share\extension"

Copy-Item $dll     $libDir -Force
Copy-Item $control $extDir -Force
Copy-Item (Join-Path $sqlDir "vector--*.sql") $extDir -Force

$count = (Get-ChildItem $extDir -Filter "vector--*.sql").Count
$hash  = (Get-FileHash (Join-Path $libDir "vector.dll") -Algorithm SHA256).Hash
Write-Host "Installed vector.dll to $libDir"
Write-Host "Installed vector.control and $count vector--*.sql files to $extDir"
Write-Host "vector.dll SHA256: $hash"
Write-Host "Next: run  CREATE EXTENSION vector;  (scripts/setup_database.py does this for the project databases)."
