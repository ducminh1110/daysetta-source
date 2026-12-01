#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""A black box for the host while the hosted macOS runs: every kernel log record (/dev/kmsg) is appended to a file and written
through to disk (O_DSYNC) in batches of a few milliseconds, so that after a host panic or hang the last seconds before it are on disk
(journald loses them). A rate-limited log (xnu.ko log_per_sec) keeps this cheap.   xnu-blackbox.py [FILE] [MAX_MB]"""
import errno, os, select, sys, time

path = sys.argv[1] if len(sys.argv) > 1 else '/var/log/xnu-blackbox.log'
limit = int(sys.argv[2]) * (1 << 20) if len(sys.argv) > 2 else 300 << 20
kfd = os.open('/dev/kmsg', os.O_RDONLY | os.O_NONBLOCK)
os.lseek(kfd, 0, os.SEEK_END)
out = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_DSYNC, 0o644)
os.write(out, f'--- black box started {time.strftime("%F %T")} ---\n'.encode())
size = os.fstat(out).st_size
poll = select.poll(); poll.register(kfd, select.POLLIN)
while True:
    poll.poll(1000)
    batch = []
    while True:
        try:
            rec = os.read(kfd, 8192)
        except OSError as e:
            if e.errno == errno.EAGAIN:
                break
            if e.errno == errno.EPIPE:      # records overwritten: carry on
                continue
            raise
        head, _, msg = rec.partition(b';')
        f = head.split(b',')                # priority,seq,usec,flags
        t = int(f[2]) / 1e6 if len(f) > 2 else 0.0
        batch.append(b'[%12.6f] %s' % (t, msg.split(b'\n')[0] + b'\n'))
        if len(batch) >= 2000:
            break
    if batch:
        data = b''.join(batch)
        os.write(out, data)
        size += len(data)
        if size > limit:                     # keep the last part only
            os.ftruncate(out, 0)
            size = 0
