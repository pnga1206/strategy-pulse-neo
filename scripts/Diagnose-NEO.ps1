[CmdletBinding()]
param(
    [Parameter(Mandatory, Position=0)]
    [string]$Date,
    [string]$Python
)

$ErrorActionPreference = 'Stop'
$root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
if (!$Python) {
    $Python = Join-Path $root '.venv\Scripts\python.exe'
    if (!(Test-Path -LiteralPath $Python -PathType Leaf)) {
        $Python = 'python.exe'
    }
}

& $Python -X utf8 -B (Join-Path $root 'diagnose_neo.py') --date $Date
if ($LASTEXITCODE -ne 0) { throw "NEO diagnostics exited with code $LASTEXITCODE." }
