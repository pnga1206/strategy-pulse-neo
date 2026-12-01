[CmdletBinding()]
param([Parameter(Mandatory, Position=0)][string]$Date)

$ErrorActionPreference = 'Stop'
$root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$python = Join-Path $root '.venv\Scripts\python.exe'
if (!(Test-Path -LiteralPath $python -PathType Leaf)) { $python = 'python.exe' }
& $python -X utf8 -B (Join-Path $root 'audit_eod_overlap.py') --date $Date
if ($LASTEXITCODE -ne 0) { throw "NEO/SSI audit exited with code $LASTEXITCODE." }
