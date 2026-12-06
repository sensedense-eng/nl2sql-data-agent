# Create database "bird" and import BIRD mini-dev (stage 2, task T1).
# Prompts for the PostgreSQL superuser password, exposes it to setup_bird.py only via $env:PGPASSWORD,
# and removes it when the script ends (success or failure). The password is never written anywhere.
#
# The superuser does exactly three things: create bird_owner, create database bird, and finally set
# bird_owner NOLOGIN. The dump is imported by bird_owner (not a superuser) with psql ON_ERROR_STOP.
# psql receives bird_owner's password in its own environment, never the superuser's.
#
# Prerequisite: data/bird/import/BIRD_dev.noowner.sql made by scripts/prepare_bird_dump.py.
#
# Usage (from the project root):
#   powershell -ExecutionPolicy Bypass -File scripts\setup_bird.ps1
#   powershell -ExecutionPolicy Bypass -File scripts\setup_bird.ps1 -Port 5433

param(
    [string]$PgHost = "localhost",
    [int]$Port = 5432,
    [string]$SuperUser = "postgres",
    [string]$Psql = "C:\Program Files\PostgreSQL\16\bin\psql.exe"
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root ".venv\Scripts\python.exe"
$setup = Join-Path $root "scripts\setup_bird.py"

if (-not (Test-Path $python)) { throw "Missing $python - create the .venv first." }
if (-not (Test-Path $Psql)) { throw "Missing $Psql - pass -Psql <path to psql.exe>." }

$secure = Read-Host -AsSecureString "PostgreSQL superuser ($SuperUser) password"
$bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
$code = 1
try {
    $env:PGPASSWORD = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr)
    & $python $setup --host $PgHost --port $Port --superuser $SuperUser --psql $Psql
    $code = $LASTEXITCODE
}
finally {
    Remove-Item Env:PGPASSWORD -ErrorAction SilentlyContinue
    [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr)
    $secure.Dispose()
}
if ($code -eq 0) { Write-Host "setup_bird finished OK; PGPASSWORD cleared." }
else { Write-Host "setup_bird FAILED (exit $code); PGPASSWORD cleared." }
exit $code
