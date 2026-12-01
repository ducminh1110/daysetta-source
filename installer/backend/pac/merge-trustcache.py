#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""One static trust cache module (xnu.ko trustcache=) from Droid-VM's bundle (u32 count, u32 offsets[count], v2 modules):
all entries of the modules, sorted by cdhash, one header.   merge-trustcache.py BUNDLE OUT"""
import struct, sys, uuid
d = open(sys.argv[1], 'rb').read()
n, = struct.unpack_from('<I', d, 0)
offs = list(struct.unpack_from(f'<{n}I', d, 4)) + [len(d)]
ent = {}
for i in range(n):
    m = d[offs[i]:offs[i + 1]]
    ver, = struct.unpack_from('<I', m, 0)
    cnt, = struct.unpack_from('<I', m, 20)
    assert ver == 2 and len(m) == 24 + cnt * 24, (i, ver, cnt, len(m))
    for k in range(cnt):
        e = m[24 + k * 24: 48 + k * 24]
        ent.setdefault(e[:20], e)
    print(f'module {i}: {cnt} entries')
rows = [ent[k] for k in sorted(ent)]
out = struct.pack('<I', 2) + uuid.uuid4().bytes + struct.pack('<I', len(rows)) + b''.join(rows)
open(sys.argv[2], 'wb').write(out)
print(f'{len(rows)} entries, {len(out)} bytes -> {sys.argv[2]}')
