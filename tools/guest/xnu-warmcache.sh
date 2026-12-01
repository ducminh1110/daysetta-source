#!/bin/bash
# Ahead-of-time warm-up of the shared Metal shader cache (llvmpipe variants) for Safari/WebKit and Chrome.
# The cache is keyed by CPU count + code generation, so it is built once per host/bundle ("fingerprint") in the background
# after login, with a corpus page that exercises gradients, filters, blur, 3D, masks, canvas 2D, WebGL, SVG, text.
# Without it the first page that uses an effect paints blank for 10-60 s while LLVM compiles that variant; with it, <10 s.
PAGE=/usr/local/share/xnulinux/wk-warm.html
B=/Library/GPUBundles/XnuCpuMetal.bundle/Contents/MacOS/XnuCpuMetal
FP="$(/usr/sbin/sysctl -n hw.ncpu)-$(/usr/bin/stat -f %m "$B" 2>/dev/null)-$(/usr/bin/sw_vers -buildVersion)"
D="$HOME/Library/Application Support/xnulinux"; FLAG="$D/warm.$FP"
[ -e "$FLAG" ] && exit 0
[ -r "$PAGE" ] || exit 0
/bin/mkdir -p "$D"
/bin/sleep "${WARM_DELAY:-45}"				# let the desktop settle first
busy() { /bin/ps -axo pcpu=,comm= | /usr/bin/awk '/WindowServer|WebKit.GPU|WebKit.WebContent|Google Chrome|XnuCpuMetal/ {s+=$1} END{print (s>60)?1:0}'; }
run() {	# run APP: open the corpus, wait for the machine to go quiet (max ~8 min), quit the app
  /usr/bin/open -g -a "$1" "$PAGE" || return
  /bin/sleep 20; quiet=0; n=0
  while [ $n -lt 96 ] && [ $quiet -lt 3 ]; do
    if [ "$(busy)" = 1 ]; then quiet=0; else quiet=$((quiet+1)); fi
    n=$((n+1)); /bin/sleep 5
  done
}
# an app the user already has open is left alone (not opened, not quit): its pages warm the cache while they are used
if ! /usr/bin/pgrep -x Safari >/dev/null; then run Safari; /usr/bin/pkill -x Safari; fi
if [ -d "/Applications/Google Chrome.app" ] && ! /usr/bin/pgrep -f "Google Chrome.app" >/dev/null; then run "Google Chrome"; /usr/bin/pkill -f "Google Chrome.app"; fi
/bin/rm -rf "$HOME/Library/Saved Application State/com.apple.Safari.savedState" "$HOME/Library/Saved Application State/com.google.Chrome.savedState"
/usr/bin/touch "$FLAG"
