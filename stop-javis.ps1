# Compatibility forwarder: the old name of stop-viki.ps1 (kept so existing scheduled tasks keep working).
& (Join-Path $PSScriptRoot 'stop-viki.ps1') @args
exit $LASTEXITCODE
