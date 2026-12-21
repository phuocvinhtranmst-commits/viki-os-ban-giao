#!/bin/bash
# Double-click in Finder to stop VIKI OS.
cd "$(dirname "$0")" || exit 1
bash "bin/viki-stop.sh"
echo ""
echo "You can close this window."
