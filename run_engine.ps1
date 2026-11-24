[CmdletBinding()]
param([switch]$Foreground)
# Compatibility entry point. The new supervisor remains attached to this process.
& (Join-Path $PSScriptRoot 'windows.ps1') -Action Start
exit $LASTEXITCODE
