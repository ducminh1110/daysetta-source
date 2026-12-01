#!/bin/sh
# Chrome on the CPU Metal device: its sandboxed GPU process cannot create the shader cache directory, so the device would not
# open; with the GPU sandbox off it does. A real keychain is not there either.
D="$(cd "$(dirname "$0")" && pwd)"
exec "$D/Google Chrome.bin" --disable-gpu-sandbox --use-mock-keychain --no-default-browser-check "$@"
