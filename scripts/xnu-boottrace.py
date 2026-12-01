#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Make the disk image's boot prefetch list from a trace of a cold boot.

    xnu-boottrace.py TRACE_TEXT LIST_OUT [BUCKET_SECONDS]

TRACE_TEXT: the lines of the kernel's mm_filemap_get_pages trace for the image's inode (see below). LIST_OUT: "offset length" per
line, the pages in the order the boot first needed them (per time bucket, sorted by offset inside it), for scripts/xnu-prefetch.py.
To trace a boot: drop the page cache, enable /sys/kernel/tracing/events/filemap/mm_filemap_get_pages, boot, then
  grep "ino=$(printf %x $(stat -c %i IMAGE))" /sys/kernel/tracing/trace > TRACE_TEXT
Measured: 2.3 GB of 6.5 GB read per boot are needed; with the list prefetched a cold boot to the desktop took 71 s instead of 128 s.
"""
import collections, re, sys
rows = []
for l in open(sys.argv[1]):
    m = re.search(r' (\d+\.\d+): mm_filemap_get_pages.*ofs=(\d+)-(\d+)', l)
    if m: rows.append((float(m.group(1)), int(m.group(2)), int(m.group(3))))
B = float(sys.argv[3]) if len(sys.argv) > 3 else 5.0
t0 = rows[0][0]; first = {}
for t, a, b in rows:
    for p in range(a >> 12, (b >> 12) + 1):
        first.setdefault(p, t - t0)
buckets = collections.defaultdict(list)
for p, t in first.items(): buckets[int(t // B)].append(p)
total = 0
with open(sys.argv[2], 'w') as f:
    for k in sorted(buckets):
        ps = sorted(buckets[k]); s = p0 = ps[0]; ranges = []
        for p in ps[1:]:
            if p - p0 > 16: ranges.append((s, p0)); s = p
            p0 = p
        ranges.append((s, p0))
        for a, b in ranges:
            f.write('%d %d\n' % (a * 4096, (b - a + 1) * 4096)); total += (b - a + 1) * 4096
print('%d requests, %.0f MB in the list' % (len(rows), total / 1e6))
