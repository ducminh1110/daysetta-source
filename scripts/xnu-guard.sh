#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
# Watches the host while the hosted macOS runs and ends it, before the host goes down, when the host is in danger:
# the host's journal growing very fast (a guest loop that logs per iteration), little free memory, little free disk.
# The host once panicked with the hosted system in such a loop (gigabytes of "Data/Stack execution not permitted" in seconds).
#   xnu-guard.sh            run until xnu.ko is unloaded (xnulinux-boot.sh starts it as the systemd unit xnu-guard)
# Limits (environment): JOURNAL_MB_PER_10S (150), MEM_MIN_MB (600), DISK_MIN_GB (4).
LOG=/var/tmp/xnu-guard.log
JMB=${JOURNAL_MB_PER_10S:-150}; MEM=${MEM_MIN_MB:-600}; DISK=${DISK_MIN_GB:-4}
jsize() { du -sb /var/log/journal 2>/dev/null | cut -f1; }
stop_xnu() {
  echo "$(date +%T) GUARD: $1: ending the hosted system" | tee -a "$LOG" | logger -t xnu-guard
  echo 1 > /sys/module/xnu/parameters/stop_run 2>/dev/null
  for _ in $(seq 1 30); do lsmod | grep -q '^xnu ' || break; sleep 1; done
  lsmod | grep -q '^xnu ' && rmmod xnu 2>/dev/null
  echo "$(date +%T) GUARD: done (xnu loaded: $(lsmod | grep -c '^xnu '))" | tee -a "$LOG"
  exit 0
}
prev=$(jsize); echo "$(date +%T) guard started: journal ${prev:-0} bytes" >> "$LOG"
while lsmod | grep -q '^xnu '; do
  sleep 10
  # heartbeat on disk: after a silent host hang the last stamp says when it stopped and in what state
  { date +%T; grep -E 'MemAvail|Dirty' /proc/meminfo; cut -d' ' -f1-3 /proc/loadavg; } > /var/tmp/xnu-heartbeat.new && sync -d /var/tmp/xnu-heartbeat.new && mv -f /var/tmp/xnu-heartbeat.new /var/tmp/xnu-heartbeat
  now=$(jsize); grow=$(( (${now:-0} - ${prev:-0}) / 1048576 )); prev=$now
  [ "$grow" -gt "$JMB" ] && stop_xnu "journal grew ${grow} MB in 10 s"
  avail=$(awk '/MemAvailable/ {print int($2/1024)}' /proc/meminfo)
  [ "${avail:-9999}" -lt "$MEM" ] && stop_xnu "MemAvailable ${avail} MB"
  free=$(df -BG --output=avail / | tail -1 | tr -dc 0-9)
  [ "${free:-999}" -lt "$DISK" ] && stop_xnu "free disk ${free} GB"
done
echo "$(date +%T) guard: xnu.ko is gone, exiting" >> "$LOG"
