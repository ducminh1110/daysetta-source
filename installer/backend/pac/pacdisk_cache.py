#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Rewrite the PAC instructions of a dyld shared cache in place, once, on disk (the same one-for-one rewrite as pacnull.h).

    pacdisk_cache.py DYLD_DIR [--apply] [--limit N]

DYLD_DIR holds dyld_shared_cache_arm64e and its sub-cache files (a mounted system volume's /System/Library/dyld). Without
--apply nothing is written: the counts only. Only the sections of every image that are marked as instructions are touched
(S_ATTR_PURE_INSTRUCTIONS / S_ATTR_SOME_INSTRUCTIONS), found through the images' Mach-O headers in the cache, so no data is
rewritten by accident. A kernel without page-hash verdicts (xnu-patches/0009) is needed: the file's code signature
covers the old bytes, its CDHash (what the trust cache holds) does not change.
"""
import os
import struct
import sys
import time

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), 'pacnull'))
import pacnull_np  # noqa: E402

SEC_INSN = 0x80000000 | 0x400


def ldraa(w):
    """LDRAA/LDRAB -> LDR/LDUR where the offset fits (pacnull_np leaves them: no single instruction in general)."""
    out = w.copy()
    m = (w & 0xFF200400) == 0xF8200400
    if not m.any():
        return out, 0
    idx = np.nonzero(m)[0]
    x = w[idx].astype(np.int64)
    off = ((x >> 12) & 0x1FF) | ((x >> 13) & 0x200)
    off = np.where(off & 0x200, off - 0x400, off) * 8  # simm10 scaled by 8
    wb = (x & 0x800) != 0
    rnrt = x & 0x3FF
    new = np.zeros(len(idx), dtype=np.int64)
    ok = np.zeros(len(idx), dtype=bool)
    pre = wb & (off >= -256) & (off <= 255)
    new[pre] = 0xF8400C00 | ((off[pre] & 0x1FF) << 12) | rnrt[pre]
    ok |= pre
    pos = ~wb & (off >= 0)
    new[pos] = 0xF9400000 | ((off[pos] >> 3) << 10) | rnrt[pos]
    ok |= pos
    neg = ~wb & (off < 0) & (off >= -256)
    new[neg] = 0xF8400000 | ((off[neg] & 0x1FF) << 12) | rnrt[neg]
    ok |= neg
    out[idx[ok]] = new[ok].astype(np.uint32)
    return out, int(ok.sum())


def rewrite_all(w):
    a, n1 = pacnull_np.rewrite(w)
    b, n2 = ldraa(a)
    return b, n1 + n2


def read_header(path):
    with open(path, 'rb') as f:
        h = f.read(0x1000)
    mo, mc = struct.unpack_from('<II', h, 0x10)
    maps = []
    with open(path, 'rb') as f:
        f.seek(mo)
        raw = f.read(mc * 32)
    for i in range(mc):
        a, s, fo, mp, ip = struct.unpack_from('<QQQii', raw, i * 32)
        maps.append((a, s, fo, ip))
    return h, maps


def main():
    args = sys.argv[1:]
    apply = '--apply' in args
    limit = None
    if '--limit' in args:
        limit = int(args[args.index('--limit') + 1])
    d = [a for a in args if not a.startswith('--') and not a.isdigit()][0]
    main_path = os.path.join(d, 'dyld_shared_cache_arm64e')
    h, mmaps = read_header(main_path)
    sub_off, sub_cnt = struct.unpack_from('<II', h, 0x188)
    img_off, img_cnt = struct.unpack_from('<II', h, 0x1C0)
    with open(main_path, 'rb') as f:
        f.seek(sub_off)
        subs = [f.read(56) for _ in range(sub_cnt)]
    files = [(main_path, mmaps)]
    for e in subs:
        suffix = e[24:56].split(b'\0')[0].decode()
        p = main_path + suffix
        if not os.path.exists(p):
            print('missing sub-cache file', p)
            continue
        files.append((p, read_header(p)[1]))
    print(f'{len(files)} cache files, {img_cnt} images')

    def locate(va):
        for fi, (p, maps) in enumerate(files):
            for a, s, fo, _ip in maps:
                if a <= va < a + s:
                    return fi, fo + (va - a), a + s - va
        return None

    # the code ranges, per file: (file offset, size)
    ranges = {}
    with open(main_path, 'rb') as f:
        f.seek(img_off)
        imgs = [struct.unpack('<QQQII', f.read(32)) for _ in range(img_cnt)]
    handles = [open(p, 'rb') for p, _ in files]
    nsec = bad = 0
    for k, (addr, *_r) in enumerate(imgs):
        if limit and k >= limit:
            break
        loc = locate(addr)
        if not loc:
            bad += 1
            continue
        fi, fo, _ = loc
        handles[fi].seek(fo)
        mh = handles[fi].read(32)
        magic, _cpu, _sub, _ft, ncmds, sizeofcmds = struct.unpack_from('<IiiIII', mh, 0)
        if magic != 0xFEEDFACF:
            bad += 1
            continue
        handles[fi].seek(fo + 32)
        lc = handles[fi].read(sizeofcmds)
        at = 0
        for _ in range(ncmds):
            cmd, size = struct.unpack_from('<II', lc, at)
            if cmd == 0x19:
                nsects, = struct.unpack_from('<I', lc, at + 64)
                for s in range(nsects):
                    sn, sg, sa, ss, so, al, ro, nr, fl, r1, r2, r3 = struct.unpack_from('<16s16sQQ8I', lc, at + 72 + s * 80)
                    if fl & SEC_INSN and ss:
                        l2 = locate(sa)
                        if not l2 or l2[2] < ss:
                            bad += 1
                            continue
                        ranges.setdefault(l2[0], []).append((l2[1], ss))
                        nsec += 1
            at += size
    # The sub-cache files that hold the cache's own stubs (branch islands between dylibs) have no image sections: one
    # executable mapping from file offset 0, the first 16 KiB of which are the cache header, then only code.
    nstub = 0
    for fi in range(1, len(files)):
        if fi in ranges:
            continue
        for a, s, fo, ip in files[fi][1]:
            if ip & 4 and fo == 0 and s > 0x4000:
                ranges.setdefault(fi, []).append((0x4000, s - 0x4000))
                nstub += 1
    print(f'{nsec} instruction sections + {nstub} stub mappings, {bad} unresolved')
    jobs = int(sys.argv[sys.argv.index('--jobs') + 1]) if '--jobs' in sys.argv else min(8, os.cpu_count() or 1)
    t0 = time.time()
    total_words, changed_words, per_file = apply_ranges([f[0] for f in files], ranges, apply, jobs)
    for fi in sorted(per_file):
        print(f'{os.path.basename(files[fi][0]):40s} ranges {len(set(ranges[fi])):5d}  rewritten {per_file[fi]}', flush=True)
    print(f'TOTAL instruction words {total_words}, rewritten {changed_words} ({100.0 * changed_words / max(total_words, 1):.2f}%), '
          f'{"APPLIED" if apply else "dry run"}, {time.time() - t0:.0f} s ({jobs} processes)')


BLOCK = 16 << 20		# bytes per task: bounds the memory of a worker whatever the size of a code range


def _block(task):
    """One block of a code range: (file index, words, changed words, [(absolute offset, new bytes) of the 4 KiB pages that changed])."""
    fi, path, off, size, apply = task
    fd = os.open(path, os.O_RDONLY)
    try:
        buf = os.pread(fd, size, off)
    finally:
        os.close(fd)
    w = np.frombuffer(buf, dtype='<u4')
    new, n = rewrite_all(w)
    pages = []
    if n and apply:
        diff = np.nonzero(new != w)[0]
        nb = new.astype('<u4').tobytes()
        for pg in np.unique((diff * 4) // 4096):         # only the 4 KiB pages that changed are written back
            a = int(pg) * 4096
            pages.append((off + a, nb[a:min(a + 4096, size)]))
    return fi, len(w), n, pages


def apply_ranges(paths, ranges, apply, jobs):
    """Rewrite the code ranges of the cache files: the numpy work in `jobs` processes (blocks, a bounded number in flight), the writes in
    this process, in the order they arrive: the Linux APFS driver's writes are experimental and are not made from several processes."""
    tasks = []
    for fi, lst in sorted(ranges.items()):
        for off, size in sorted(set(lst)):
            size -= size % 4
            pos = 0
            while pos < size:
                n = min(BLOCK, size - pos)
                tasks.append((fi, paths[fi], off + pos, n, apply))
                pos += n
    total = changed = 0; per_file = {fi: 0 for fi in ranges}; fds = {}
    def write(res):
        nonlocal total, changed
        fi, words, n, pages = res
        total += words; changed += n; per_file[fi] += n
        if pages:
            if fi not in fds: fds[fi] = os.open(paths[fi], os.O_RDWR)
            for o, data in pages: os.pwrite(fds[fi], data, o)
    done = 0; last = time.time()
    if jobs <= 1:
        for t in tasks:
            write(_block(t)); done += 1
    else:
        import concurrent.futures as cf
        with cf.ProcessPoolExecutor(jobs) as ex:
            it = iter(tasks); window = set()
            for t in it:
                window.add(ex.submit(_block, t))
                if len(window) >= jobs * 2: break
            while window:
                fin, window = cf.wait(window, return_when=cf.FIRST_COMPLETED)
                for f in fin:
                    write(f.result()); done += 1
                    nxt = next(it, None)
                    if nxt is not None: window.add(ex.submit(_block, nxt))
                if time.time() - last > 10:
                    last = time.time(); print(f'progress {done}/{len(tasks)} blocks', flush=True)
    for fd in fds.values():
        os.fsync(fd); os.close(fd)
    return total, changed, per_file


if __name__ == '__main__':
    main()
