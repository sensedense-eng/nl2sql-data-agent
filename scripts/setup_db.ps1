# Initialise PostgreSQL for data_agent.
# Prompts for the PostgreSQL superuser password, exposes it to the setup process only via
# $env:PGPASSWORD, and removes it when the script ends (success or failure).
# The password is never written to .env or any other file.
#
# Usage (from the project root):
#   powershell -ExecutionPolicy Bypass -File scripts\setup_db.ps1
#   powershell -ExecutionPolicy Bypass -File scripts\setup_db.ps1 -Port 5433
#   powershell -ExecutionPolicy Bypass -File scripts\setup_db.ps1 -InjOnly   # only rebuild olist_inj

param(
    [string]$PgHost = "localhost",
    [int]$Port = 5432,
    [string]$SuperUser = "postgres",
    [switch]$InjOnly
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root ".venv\Scripts\python.exe"
$setup = Join-Path $root "scripts\setup_db.py"

if (-not (Test-Path $python)) { throw "Missing $python - create the .venv first." }

$secure = Read-Host -AsSecureString "PostgreSQL superuser ($SuperUser) password"
$bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
$code = 1
try {
    $env:PGPASSWORD = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr)
    $extra = @()
    if ($InjOnly) { $extra += "--inj-only" }
    & $python $setup --host $PgHost --port $Port --superuser $SuperUser @extra
    $code = $LASTEXITCODE
}
finally {
    Remove-Item Env:PGPASSWORD -ErrorAction SilentlyContinue
    [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr)
    $secure.Dispose()
}
if ($code -eq 0) { Write-Host "setup_db finished OK; PGPASSWORD cleared." }
else { Write-Host "setup_db FAILED (exit $code); PGPASSWORD cleared." }
exit $code
