#!/bin/bash
# launchbench.sh APP...: time from `open -a` to the app's first on-screen window, then kill it
now() { perl -MTime::HiRes=time -e 'printf "%.3f\n", time'; }
for a in "$@"; do
  t0=$(now); open -a "$a"; n=0
  while ! /usr/local/bin/winlist 2>/dev/null | grep -q "^$a .*onscreen 1"; do sleep 0.1; n=$((n+1)); [ $n -gt 600 ] && break; done
  t1=$(now); echo "$a $(perl -e "printf '%.2f', $t1-$t0")s"
  sleep ${HOLD:-6}; killall "$a" 2>/dev/null; sleep 1
done
