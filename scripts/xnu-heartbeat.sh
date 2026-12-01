#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
# While the hosted system runs: every 3 seconds, a line on disk (synced) with what is needed after a silent host death to tell
# which CPUs stopped first: the timer interrupt count and the steal time of every CPU, load, free memory, I/O and CPU pressure.
#   xnu-heartbeat.sh        runs until xnu.ko is unloaded (xnulinux-boot.sh starts it as the systemd unit xnu-heartbeat)
# Output: /var/tmp/xnu-hb.log (capped at 8 MB, then the older half is dropped).
OUT=/var/tmp/xnu-hb.log
while lsmod | grep -q '^xnu '; do
  {
    printf '%s ' "$(date +%T.%N | cut -c1-12)"
    awk '$1=="10:"{printf "tick"; for(i=2;i<=9;i++) printf " %s",$i; printf " | "}' /proc/interrupts
    awk '/^cpu[0-9]/{printf "%s ",$9} END{printf "| "}' /proc/stat
    cut -d' ' -f1-3 /proc/loadavg | tr '\n' ' '
    awk '/MemAvailable/{printf "avail %dM ",$2/1024}' /proc/meminfo
    awk '/^some/{split($2,a,"=");printf "io-some %s ",a[2]}' /proc/pressure/io
    awk '/^some/{split($2,a,"=");printf "cpu-some %s",a[2]}' /proc/pressure/cpu
    echo
  } >> "$OUT"
  sync -d "$OUT" 2>/dev/null
  if [ "$(stat -c %s "$OUT" 2>/dev/null || echo 0)" -gt 8388608 ]; then tail -c 4194304 "$OUT" > "$OUT.new" && mv -f "$OUT.new" "$OUT"; fi
  sleep 3
done
