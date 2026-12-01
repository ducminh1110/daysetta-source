#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
# Before the hosted macOS starts by itself after the host's boot: at most 3 automatic starts in 30 minutes (a start that panics
# the host again would otherwise loop for ever: panic, kdump, reboot, start). Exit 1: do not start (start it by hand).
F=/var/tmp/xnulinux-autostarts
NOW=$(date +%s)
touch "$F"
awk -v now="$NOW" 'now - $1 < 1800' "$F" > "$F.new" 2>/dev/null; mv -f "$F.new" "$F"
if [ "$(wc -l < "$F")" -ge 3 ]; then echo "xnulinux: 3 automatic starts in the last 30 minutes: not starting macOS" >&2; exit 1; fi
echo "$NOW" >> "$F"
