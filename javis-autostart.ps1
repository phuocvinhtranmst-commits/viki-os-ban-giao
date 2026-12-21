# Compatibility forwarder: the old name of viki-autostart.ps1 (kept so existing scheduled tasks keep working).
& (Join-Path $PSScriptRoot 'viki-autostart.ps1') @args
exit $LASTEXITCODE
