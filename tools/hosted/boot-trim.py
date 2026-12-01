#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Mark launchd jobs disabled for a faster desktop boot, on a mounted Data volume (XNU stopped).

    boot-trim.py DATA_MOUNT [--undo]
Reads boot-disable-system.txt and boot-disable-user.txt (next to this file) and writes them into
DATA/private/var/db/com.apple.xpc.launchd/disabled.plist (system domain) and disabled.501.plist (user 501).
Jobs that were disabled before this script ran are kept; --undo removes only the labels this script listed.
"""
import os, plistlib, sys
here = os.path.dirname(os.path.abspath(__file__))
root = sys.argv[1]; undo = '--undo' in sys.argv
d = os.path.join(root, 'private/var/db/com.apple.xpc.launchd'); os.makedirs(d, exist_ok=True)
for fname, plist in (('boot-disable-system.txt', 'disabled.plist'), ('boot-disable-user.txt', 'disabled.501.plist')):
    labels = [l.strip() for l in open(os.path.join(here, fname)) if l.strip() and not l.startswith('#')]
    p = os.path.join(d, plist)
    cur = plistlib.load(open(p, 'rb')) if os.path.exists(p) else {}
    for l in labels:
        if undo: cur.pop(l, None)
        else: cur[l] = True
    tmp = p + '.new'
    plistlib.dump(cur, open(tmp, 'wb')); os.chown(tmp, 0, 0); os.chmod(tmp, 0o644); os.replace(tmp, p)
    print('%s: %d labels %s, %d entries now' % (plist, len(labels), 'enabled again' if undo else 'disabled', len(cur)))
