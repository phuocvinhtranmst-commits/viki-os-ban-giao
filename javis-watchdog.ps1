# Compatibility forwarder: the old name of viki-watchdog.ps1 (kept so existing scheduled tasks keep working).
& (Join-Path $PSScriptRoot 'viki-watchdog.ps1') @args
exit $LASTEXITCODE
