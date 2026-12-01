#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Keep the disk image's boot working set in the host's RAM (mlock): the hosted system's use of other parts of the disk
(applications, caches) cannot push it out of the page cache, so the next boot does not read it again.

    xnu-pin.py LIST DISK        LIST: "offset length" per line (scripts/xnu-boottrace.py); runs until it is stopped
Memory: the size of the list (2.5 GB of the host's 5.8 GB). Needs root and an unlimited RLIMIT_MEMLOCK.
"""
import ctypes, os, signal, sys, time
PROT_READ, MAP_SHARED, MAP_LOCKED, MAP_POPULATE = 1, 1, 0x2000, 0x8000
lst, disk = sys.argv[1], sys.argv[2]
rs = sorted(tuple(int(v) for v in l.split()) for l in open(lst) if l.strip())
merged = []
for off, ln in rs:                      # merge touching/overlapping ranges
    if merged and off <= merged[-1][0] + merged[-1][1]:
        end = max(merged[-1][0] + merged[-1][1], off + ln); merged[-1] = (merged[-1][0], end - merged[-1][0])
    else:
        merged.append((off, ln))
libc = ctypes.CDLL('libc.so.6', use_errno=True)
libc.mmap.restype = ctypes.c_void_p
libc.mmap.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_long]
fd = os.open(disk, os.O_RDONLY)
n = pinned = failed = 0; t0 = time.time()
for off, ln in merged:
    p = libc.mmap(None, ln, PROT_READ, MAP_SHARED | MAP_LOCKED | MAP_POPULATE, fd, off)
    if p in (None, ctypes.c_void_p(-1).value):
        failed += 1
        continue
    n += 1; pinned += ln
print('pin: %d ranges, %.0f MB locked in RAM in %.1f s (%d failed)' % (n, pinned / 1e6, time.time() - t0, failed), flush=True)
signal.pause()
