#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Reseal corecrypto's FIPS integrity values in a dyld shared cache whose code pacdisk_cache.py rewrote.

    pacdisk_fips.py DYLD_DIR [--apply]

corecrypto's user-space power-on self test (cc_fips_test, run by launchd at boot) computes HMAC-SHA256 (key: one zero byte) of its image's
__TEXT,__text and compares it with the 32 bytes in __TEXT,__fips_hmacs. The PAC rewrite changes the code, the test fails with
"fipspost_post_integrity: -74", the process aborts and the kernel panics. The values are recomputed here for every libcorecrypto image of
the cache (the same as hmacfiletool does when Apple builds the cache; scripts/kc-build.py seal_fips does it for the kernel's own copy).
Idempotent: an image whose value already matches is left alone. Without --apply nothing is written."""
import hashlib, hmac, os, struct, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pacdisk_cache as pc


def main():
    d = [a for a in sys.argv[1:] if not a.startswith('--')][0]; apply = '--apply' in sys.argv
    main_path = os.path.join(d, 'dyld_shared_cache_arm64e')
    h, mm = pc.read_header(main_path)
    sub_off, sub_cnt = struct.unpack_from('<II', h, 0x188); img_off, img_cnt = struct.unpack_from('<II', h, 0x1C0)
    f = open(main_path, 'rb'); f.seek(sub_off); subs = [f.read(56) for _ in range(sub_cnt)]
    files = [(main_path, mm)]
    for e in subs: files.append((main_path + e[24:56].split(b'\0')[0].decode(), None))
    files = [(p, m if m is not None else pc.read_header(p)[1]) for p, m in files]
    hs = [open(p, 'r+b' if apply else 'rb') for p, _ in files]

    def locate(va):
        for fi, (p, maps) in enumerate(files):
            for a, s, fo, _ip in maps:
                if a <= va < a + s: return fi, fo + (va - a), a + s - va

    f.seek(img_off); imgs = [struct.unpack('<QQQII', f.read(32)) for _ in range(img_cnt)]
    done = changed = 0
    for addr, _mt, _ino, po, _ in imgs:
        f.seek(po); path = f.read(256).split(b'\0')[0].decode()
        if 'libcorecrypto' not in path: continue
        fi, fo, _ = locate(addr); hs[fi].seek(fo); mh = hs[fi].read(32)
        nc, sz = struct.unpack_from('<II', mh, 16); hs[fi].seek(fo + 32); lc = hs[fi].read(sz)
        at = 0; secs = {}
        for _ in range(nc):
            cmd, size = struct.unpack_from('<II', lc, at)
            if cmd == 0x19:
                ns, = struct.unpack_from('<I', lc, at + 64)
                for s in range(ns):
                    sn, sg, sa, ss = struct.unpack_from('<16s16sQQ', lc, at + 72 + s * 80)
                    secs[(sg.split(b'\0')[0].decode(), sn.split(b'\0')[0].decode())] = (sa, ss)
            at += size
        if ('__TEXT', '__text') not in secs or ('__TEXT', '__fips_hmacs') not in secs: continue
        (ta, tl), (ha, hl) = secs[('__TEXT', '__text')], secs[('__TEXT', '__fips_hmacs')]
        lt, lh = locate(ta), locate(ha)
        if not lt or not lh or lt[2] < tl or lh[2] < hl or hl != 32: print('cannot locate', path); continue
        hs[lt[0]].seek(lt[1]); text = hs[lt[0]].read(tl)
        want = hmac.new(b'\x00', text, hashlib.sha256).digest()
        hs[lh[0]].seek(lh[1]); have = hs[lh[0]].read(32)
        done += 1
        if want == have: print('%s: sealed already' % path); continue
        changed += 1
        print('%s: %s -> %s' % (path, have.hex()[:16], want.hex()[:16]))
        if apply:
            hs[lh[0]].seek(lh[1]); hs[lh[0]].write(want); hs[lh[0]].flush()
    for x in hs: x.close()
    print('%d libcorecrypto images, %d resealed' % (done, changed))


main()
