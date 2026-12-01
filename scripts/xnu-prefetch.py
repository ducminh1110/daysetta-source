#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Read the disk image's boot working set into the host's page cache ahead of the hosted system (ahead-of-time for the disk).

    xnu-prefetch.py LIST DISK [THREADS]

LIST has one "offset length" per line (bytes), in the order the first boot needed them (xnu-boottrace.sh makes it from the
read requests of a boot). The hosted system's first reads then hit the cache instead of waiting for the disk, one
synchronous request at a time. Runs ahead of the boot (the disk reads this at its sequential speed, far faster than the boot asks).
"""
import os, sys, threading, time

lst, disk = sys.argv[1], sys.argv[2]
nthreads = int(sys.argv[3]) if len(sys.argv) > 3 else 2
ranges = [tuple(int(v) for v in l.split()) for l in open(lst) if l.strip()]
fd = os.open(disk, os.O_RDONLY)
lock = threading.Lock(); pos = [0]; done = [0]
t0 = time.time()

CHUNK = 1 << 20

def worker():
    # synchronous reads (queue depth = the number of threads): the disk's queue stays short, so the hosted system's own,
    # urgent reads are not stuck behind thousands of prefetch requests (posix_fadvise WILLNEED queued them all at once)
    buf = bytearray(CHUNK)
    while True:
        with lock:
            i = pos[0]; pos[0] += 1
        if i >= len(ranges): return
        off, ln = ranges[i]
        while ln > 0:
            n = min(ln, CHUNK)
            try: os.preadv(fd, [memoryview(buf)[:n]], off)
            except OSError: break
            off += n; ln -= n; done[0] += n

ts = [threading.Thread(target=worker) for _ in range(nthreads)]
for t in ts: t.start()
for t in ts: t.join()
print('prefetch: %d ranges, %.0f MB read in %.1f s' % (len(ranges), done[0] / 1e6, time.time() - t0))
