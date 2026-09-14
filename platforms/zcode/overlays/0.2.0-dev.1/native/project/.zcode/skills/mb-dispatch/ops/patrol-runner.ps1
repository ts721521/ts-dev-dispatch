[CmdletBinding()]
param([Parameter(Mandatory=$true)][ValidateSet('cycle','sentinel')][string]$Command,[Parameter(ValueFromRemainingArguments=$true)][string[]]$RuntimeArguments)
$skillRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$patrol = Join-Path $skillRoot 'scripts\patrol.py'
if (-not (Test-Path -LiteralPath $patrol -PathType Leaf)) { throw 'ZCode patrol runner invalid' }
& python $patrol --runner $Command --skill-root $skillRoot @RuntimeArguments
exit $LASTEXITCODE
