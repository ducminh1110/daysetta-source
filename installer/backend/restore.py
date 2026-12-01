# SPDX-License-Identifier: GPL-2.0-only
"""From an IPSW to the macOS disk image, on Linux. This is the pipeline that built this project's own mac.img (macOS 27.2):

  download   product.py inputs          Droid-VM: the members the virtual Mac needs, by HTTP ranges, checked against Apple's
                                        manifest; AEA decryption with the ipsw tool; kernelcache, trust caches
  restore    make-macos-disk.py         Droid-VM: the APFS container (System with the cryptex merged in, Data, Preboot, VM,
                                        Update, Hardware, xART) written with the Linux apfs-rw driver
  account    post-disk.sh               the GUID partition table around the container, the Data volume's xnulinux settings
                                        (account, console shell, disabled daemons, keyboard, sysctl), the GPU plugin
  patch      pacdisk_cache/macho.py     PAC instructions rewritten on the disk, only when this CPU has no pointer authentication
  kernel     product.py kc + merge-trustcache.py   the kernel collection (our XNU + Apple's kexts from the kernelcache) and the trust cache

The Droid-VM tree (github.com/Droid-VM/macOS-DroidVM) provides the first two and the kernel collection; DSI_DVM names a
writable copy of it (the installer image carries a stripped one). STATUS: each step ran by hand on this machine to make
mac.img; they have not been run in sequence through this installer, and the version is the one Droid-VM's configuration
names (27.2).
"""
import contextlib, json, os, re, shutil, subprocess, sys, tempfile, time

HERE = os.path.dirname(os.path.abspath(__file__))
os.environ.setdefault('HOME', '/root')	# a systemd service has no HOME, and the Go tools (ipsw) refuse to run without one
TAG = os.environ.get('MACOS_TAG', '27.2')
PART_TYPE = '69646961-6700-11AA-AA11-00306543ECAC'	# Apple's ISC container, the type of the disk that boots (kexts/XnuApfsVisibility.cpp)


def dvm_src():
    for p in (os.environ.get('DSI_DVM'), '/usr/lib/daysetta/dvm', os.path.expanduser('~/w/dvm')):
        if p and os.path.exists(os.path.join(p, 'scripts/make-macos-disk.py')): return p
    return ''


def available():
    d = dvm_src()
    if not d: return False, 'the Droid-VM tree (scripts/make-macos-disk.py) is not installed'
    if not os.path.exists(os.path.join(d, 'sources/linux-apfs-rw/apfs.ko')): return False, 'apfs.ko (Linux APFS read-write driver) is not built for this kernel'
    if os.geteuid() != 0 and not shutil.which('sudo'): return False, 'root is needed'
    return True, ''


def run_logged(ctx, i, cmd, expect_s, env=None, cwd=None, measure=None, label=''):
    """Run a long command: its lines go to the log, progress is the share of its expected time (or measure() in 0..1)."""
    ctx.log('$ ' + ' '.join(map(str, cmd)))
    e = dict(os.environ, GIT_TERMINAL_PROMPT='0', GIT_CONFIG_COUNT='1', GIT_CONFIG_KEY_0='safe.directory', GIT_CONFIG_VALUE_0='*', **(env or {}))	# the copied tree belongs to another uid: git must trust it; nothing may wait for a prompt on the console
    p = subprocess.Popen(cmd, cwd=cwd, env=e, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
    t0 = time.time(); last = 0
    import threading, select
    tail = []
    def reader():
        for line in p.stdout:
            line = line.rstrip()
            tail.append(line); del tail[:-30]
            if line: ctx.log(line[:200])
    th = threading.Thread(target=reader, daemon=True); th.start()
    while p.poll() is None:
        time.sleep(1)
        frac = measure() if measure else min(0.95, (time.time() - t0) / expect_s)
        ctx.progress(i, min(0.99, frac), label)
    th.join(5)
    if p.returncode: raise RuntimeError('%s failed (%d): %s' % (os.path.basename(str(cmd[1] if len(cmd) > 1 else cmd[0])), p.returncode, ' | '.join(tail[-3:])))


def workdvm(ctx):
    """A writable Droid-VM tree in the work area (artifacts and out/ live on the target disk, not in the read-only live image)."""
    dst = os.path.join(ctx.work, 'dvm')
    if not os.path.exists(os.path.join(dst, 'scripts/make-macos-disk.py')):
        src = dvm_src()
        if not src: raise RuntimeError('the Droid-VM tree (scripts/make-macos-disk.py) is not installed')
        os.makedirs(dst, exist_ok=True)
        light = ['--exclude', '/out', '--exclude', '/toolchains', '--exclude', '/sources'] if ctx.cfg.get('inputs_only') else []	# only the fetch scripts are needed to build an inputs volume
        subprocess.run(['rsync', '-a', '--exclude', '/artifacts', '--exclude', '/research', '--exclude', '/.git'] + light + [src + '/', dst + '/'], check=True)
    # a real directory inside the tree: Droid-VM's scripts refuse a path that leaves the tree, and a symlink resolves outside it
    link = os.path.join(dst, 'artifacts')
    if os.path.islink(link): os.unlink(link)
    os.makedirs(link, exist_ok=True)
    return dst


def dirsize(path):
    t = 0
    for r, _, fs in os.walk(path):
        for f in fs:
            try: t += os.path.getsize(os.path.join(r, f))
            except OSError: pass
    return t


def prefer_ipv4(ctx):
    """Apple's CDN names have IPv6 addresses. On a network without working IPv6 every new connection waits for the IPv6 attempt to time
    out first, which makes a download crawl: make getaddrinfo list IPv4 first, and switch IPv6 off when it cannot reach anything."""
    try:
        open('/etc/gai.conf', 'a').write('\nprecedence ::ffff:0:0/96  100\n')
    except OSError: pass
    import socket
    try:
        socket.create_connection(('2606:4700:4700::1111', 443), timeout=3).close()
    except OSError:
        subprocess.run(['sysctl', '-qw', 'net.ipv6.conf.all.disable_ipv6=1', 'net.ipv6.conf.default.disable_ipv6=1'], capture_output=True)
        ctx.log('IPv6 does not work on this network: switched off (it made every download connection wait)')


def seed_from_volume(ctx, i, art):
    """A volume labelled DAYSETTA-MACOS (tools/openstack/make-inputs-volume.py) carries the restore image's members: copy them in instead of
    downloading. Anything missing or partial is then fetched as usual."""
    import probe
    if os.path.exists(os.path.join(art, '.seeded')): return True
    for dev in probe.inputs_volumes():
        mnt = '/run/dsi-inputs'; os.makedirs(mnt, exist_ok=True)
        if subprocess.run(['mount', '-o', 'ro', dev, mnt], capture_output=True).returncode: continue
        try:
            src = os.path.join(mnt, 'macos-' + ((ctx.cfg.get('ipsw') or {}).get('version') or '27.2'))
            if not os.path.isdir(src): src = os.path.join(mnt, 'macos-27.2')
            if not os.path.isdir(src): continue
            ctx.log('Using the attached volume %s: no download needed' % dev)
            total = dirsize(src) or 1; os.makedirs(art, exist_ok=True)
            with open('/run/dsi-seed.log', 'w') as errlog:
                p = subprocess.Popen(['rsync', '-a', '--exclude', '*.part', '--exclude', '*.chunks', src + '/', art + '/'], stdout=errlog, stderr=errlog)
                while p.poll() is None:
                    time.sleep(1); ctx.progress(i, min(0.4, 0.4 * dirsize(art) / total), 'Copying from the attached volume — %.1f of %.1f GB' % (dirsize(art) / 1e9, total / 1e9))
            if p.returncode:
                ctx.log('Copy from %s failed (%s): the missing parts are downloaded instead' % (dev, open('/run/dsi-seed.log').read()[-200:].strip())); continue
            open(os.path.join(art, '.seeded'), 'w').close()
            return True
        finally:
            subprocess.run(['umount', mnt], capture_output=True)
    return False


def fetch_inputs(ctx, i):
    """The restore image's members, fetched in parallel (several members at once, each by many ranged connections) and decrypted as soon
    as each is here, then product.py inputs finishes (trust bundle, kernel collection) and skips everything already present."""
    import json, threading, concurrent.futures, glob, tempfile, shlex
    if not ctx.cfg.get('inputs_only'): prefer_ipv4(ctx)
    ctx.progress(i, 0.0, 'Copying the build tools to the disk')
    dvm = workdvm(ctx); art = os.path.join(dvm, 'artifacts', TAG)
    cfg = json.load(open(os.path.join(dvm, 'configs/product-k27.json')))['inputs']
    ipsw = os.path.join(dvm, 'toolchains/ipsw/ipsw') if os.path.exists(os.path.join(dvm, 'toolchains/ipsw/ipsw')) else 'ipsw'
    env = dict(os.environ, HOME=os.environ.get('HOME', '/root'), PATH='/usr/lib/llvm-21/bin:' + os.environ.get('PATH', ''), MACOS_TAG=TAG)
    rel = lambda p: os.path.relpath(p, dvm)
    def sh(cmd, what):
        p = subprocess.run(cmd, shell=isinstance(cmd, str), cwd=dvm, env=env, capture_output=True, text=True)
        if p.returncode: raise RuntimeError('%s failed (%d): %s' % (what, p.returncode, (p.stderr or p.stdout).strip()[-400:]))
        return p.stdout
    seed_from_volume(ctx, i, art)
    ctx.log('Reading the restore image index')
    plan = []
    for src in cfg['ipsws']:
        inv = os.path.join(art, src['inventory']); ident = os.path.join(inv, 'identities.json')
        if not os.path.exists(ident):
            sh('python3 scripts/macos-inputs.py --profile %s --output %s' % (src['profile'], rel(inv)), 'inventory')
        entries = [e for e in json.load(open(ident))['identities'] if e['device_class'] == src['identity'] and e['variant'] == 'macOS Customer' and e['restore_behavior'] == 'Erase']
        if len(entries) != 1: raise RuntimeError('%s: identity %s is not there exactly once' % (src['profile'], src['identity']))
        for m in src['members']:
            comp = entries[0]['components'][m['component']]
            target = os.path.join(art, m['to']); fetched = os.path.join(os.path.dirname(target), os.path.basename(comp['path']))
            plan.append({'component': m['component'], 'src': src, 'inv': ident, 'target': target, 'fetched': fetched, 'aea': bool(m.get('aea')),
                         'size': int(comp.get('compressed_size') or comp.get('size') or 0), 'jobs': 16 if int(comp.get('size') or 0) > 1e9 else 6, 'state': 'wait'})
    cap = int(os.environ.get('DSI_TEST_MAX_MEMBER_MB', '0'))	# test knob: only the members below this size (a trial of this stage without 13 GB)
    if cap: plan = [m for m in plan if m['size'] <= cap << 20]
    total = sum(m['size'] for m in plan) or 1
    ctx.log('To fetch: %.1f GB in %d parts' % (total / 1e9, len(plan)))

    def work(m):
        try:
            if os.path.exists(m['target']) or (ctx.cfg.get('inputs_only') and os.path.exists(m['fetched'])): m['state'] = 'done'; return
            os.makedirs(os.path.dirname(m['target']), exist_ok=True)
            if not os.path.exists(m['fetched']):
                m['state'] = 'fetch'
                sh('python3 scripts/macos-fetch-member.py %s --profile %s --inventory %s --identity %s --output-dir %s --jobs %d' % (
                    shlex.quote(m['component']), m['src']['profile'], rel(m['inv']), m['src']['identity'], rel(os.path.dirname(m['target'])), m['jobs']), 'fetch ' + m['component'])
            if m['aea'] and not ctx.cfg.get('inputs_only'):
                m['state'] = 'decrypt'
                key = sh([ipsw, 'fw', 'aea', '--key', m['fetched']], 'aea key of ' + m['component']).split()[-1]
                with tempfile.TemporaryDirectory(dir=os.path.dirname(m['target'])) as scratch:
                    sh([ipsw, 'fw', 'aea', '-b', key, '-o', scratch, m['fetched']], 'decrypt ' + m['component'])
                    plain, = os.listdir(scratch); os.replace(os.path.join(scratch, plain), m['target'])
                os.unlink(m['fetched'])
            elif m['fetched'] != m['target'] and not ctx.cfg.get('inputs_only'):
                os.replace(m['fetched'], m['target'])
            m['state'] = 'done'
        except Exception as e:
            m['state'] = 'error'; m['error'] = e; raise

    def have():
        n = 0
        for m in plan:
            if m['state'] == 'done': n += m['size']; continue
            # a .part file is allocated at its full size from the start: the blocks written so far are the progress
            sizes = [(os.stat(f).st_blocks * 512 if f.endswith('.part') else os.path.getsize(f)) for f in glob.glob(m['fetched'] + '*') if os.path.isfile(f) and not f.endswith('.chunks')]
            n += min(m['size'], max(sizes or [0])) if m['state'] in ('fetch', 'wait') else m['size']
        return n
    dec_total = sum(m['size'] for m in plan if m['aea'] and not ctx.cfg.get('inputs_only')) or 1
    hist = []; t0 = time.time()
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        futs = [ex.submit(work, m) for m in plan]
        while not all(f.done() for f in futs):
            time.sleep(1)
            got = have(); now = time.time(); hist.append((now, got)); hist[:] = [h for h in hist if now - h[0] < 20]
            speed = (hist[-1][1] - hist[0][1]) / max(1e-6, hist[-1][0] - hist[0][0]) if len(hist) > 2 else 0
            dec = sum(m['size'] for m in plan if m['aea'] and m['state'] in ('decrypt', 'done'))
            ctx.progress(i, min(0.92, 0.85 * got / total + 0.15 * dec / dec_total),
                         'Downloading — %.1f of %.1f GB, %.1f MB/s%s' % (got / 1e9, total / 1e9, speed / 1e6, ' (decrypting)' if any(m['state'] == 'decrypt' for m in plan) else ''))
        for f in futs: f.result()          # the first error, with the tool's own message
    ctx.log('Fetched and decrypted in %.0f s' % (time.time() - t0))
    if cap or ctx.cfg.get('inputs_only'): return
    ctx.progress(i, 0.93, 'Finishing')
    run_logged(ctx, i, ['python3', 'scripts/product.py', 'inputs'], 120, cwd=dvm, label='Finishing', env={'MACOS_TAG': TAG})


def build_container(ctx, i):
    dvm = workdvm(ctx); art = os.path.join(dvm, 'artifacts', TAG)
    img = ctx.root + '/var/lib/daysetta/macos.img'
    if os.path.exists(img + '.conf') or os.path.exists(os.path.join(art, 'disk/disk.json')):
        ctx.log('The macOS volumes are already made: not made again'); return
    subprocess.run(['sysctl', '-w', 'kernel.apparmor_restrict_unprivileged_userns=0'], capture_output=True)	# the builder uses user namespaces
    if not subprocess.run(['grep', '-q', '^apfs ', '/proc/modules']).returncode == 0:
        subprocess.run(['insmod', os.path.join(dvm, 'sources/linux-apfs-rw/apfs.ko')], check=True)
    shutil.rmtree(os.path.join(art, 'disk'), ignore_errors=True)
    run_logged(ctx, i, ['python3', 'scripts/make-macos-disk.py', '--size-gib', str(int(ctx.cfg['macos_gb'])), os.path.join(art, 'disk')], 900,
               cwd=dvm, env={'MACOS_TAG': TAG}, label='Writing the macOS volumes')


def account(ctx, i):
    dvm = workdvm(ctx); art = os.path.join(dvm, 'artifacts', TAG); u = ctx.cfg['user']
    img = ctx.root + '/var/lib/daysetta/macos.img'
    os.makedirs(os.path.dirname(img), exist_ok=True)
    if os.path.exists(img + '.conf') and not os.path.exists(os.path.join(art, 'disk/data-store.img')):
        ctx.log('The account and the Data volume are already set up'); load_image(ctx); fix_gpt(ctx)
        return
    env = {'POC': os.path.abspath(os.path.join(HERE, '..', '..')), 'DVM': dvm, 'DS_USER': u['name'], 'DS_PASSWORD': u['password'],
           'DS_REALNAME': u.get('full_name', ''), 'DS_AUTOLOGIN': '1' if u.get('autologin') else '0'}
    run_logged(ctx, i, ['bash', os.path.join(HERE, 'post-disk.sh'), os.path.join(art, 'disk'), img], 600, env=env, label='Creating your account')
    load_image(ctx); fix_gpt(ctx)


def load_image(ctx):
    """ctx.img and ctx.info from the files on the target (a resumed run skips the stage that sets them)."""
    ctx.img = ctx.root + '/var/lib/daysetta/macos.img'
    if os.path.exists(ctx.img + '.conf'):
        for l in open(ctx.img + '.conf'):
            k, _, v = l.strip().partition('=')
            if k: ctx.info[k] = v


def geometry(ctx):
    """Where the APFS container sits in the image file: (offset, bytes). From the conf, else from the build's disk.json."""
    if ctx.info.get('CONTAINER_OFFSET'): return int(ctx.info['CONTAINER_OFFSET']), int(ctx.info['CONTAINER_BYTES'])
    j = os.path.join(ctx.work, 'dvm/artifacts', TAG, 'disk/disk.json')
    if os.path.exists(j):
        d = json.load(open(j)); return int(d['window_offset']), int(d['bytes'])
    return None


def fix_gpt(ctx):
    """The partition must start exactly where the container does. gdisk moves a requested start to a 2048-sector boundary unless told
    not to (-a 1), and then the container is read from the wrong place: 'bad superblock' at the first mount (and xnu.ko's XnuDisk
    would not find it either). An image made that way is repaired here."""
    load_image(ctx); g = geometry(ctx)
    if not g: ctx.log('Container position unknown: the partition table is not checked'); return
    off, n = g
    out = subprocess.run(['sgdisk', '-i', '1', ctx.img], capture_output=True, text=True).stdout
    m1, m2 = re.search(r'First sector: (\d+)', out), re.search(r'Last sector: (\d+)', out)
    want = (off // 512, (off + n) // 512 - 1)
    m3 = re.search(r'Partition GUID code: (\S+)', out)
    if m1 and m2 and m3 and (int(m1.group(1)), int(m2.group(1))) == want and m3.group(1).upper() == PART_TYPE: return
    ctx.log('Repairing the partition table: the container starts at sector %d, the table said %s (type %s)' % (want[0], m1.group(1) if m1 else '?', m3.group(1) if m3 else '?'))
    subprocess.run(['sgdisk', '-d', '1', ctx.img], capture_output=True)
    subprocess.run(['sgdisk', '-a', '1', '-n', '1:%d:%d' % want, '-t', '1:' + PART_TYPE, '-c', '1:Container', ctx.img], check=True, capture_output=True)


def ensure_apfs():
    if subprocess.run(['grep', '-q', '^apfs ', '/proc/modules']).returncode == 0: return
    d = dvm_src()
    subprocess.run(['insmod', os.path.join(d, 'sources/linux-apfs-rw/apfs.ko')], check=True)


@contextlib.contextmanager
def volume(img, idx, rw):
    """One APFS volume of the image mounted (the apfs-rw driver must have only one volume mounted at a time)."""
    ensure_apfs()
    out = subprocess.run(['sgdisk', '-i', '1', img], capture_output=True, text=True).stdout
    first = int(re.search(r'First sector: (\d+)', out).group(1)); last = int(re.search(r'Last sector: (\d+)', out).group(1))
    loop = subprocess.run(['losetup', '--find', '--show'] + ([] if rw else ['--read-only']) + ['--offset', str(first * 512), '--sizelimit', str((last - first + 1) * 512), img],
                          capture_output=True, text=True, check=True).stdout.strip()
    m = tempfile.mkdtemp()
    try:
        subprocess.run(['mount', '-t', 'apfs', '-o', ('readwrite' if rw else 'ro') + ',vol=%d' % idx, loop, m], check=True)
        yield m
    finally:
        subprocess.run(['sync']); subprocess.run(['umount', m]); subprocess.run(['losetup', '-d', loop]); os.rmdir(m)


def adapt(ctx, i):
    """PAC rewrite of the dyld cache and every arm64e Mach-O on the disk: only for a CPU without pointer authentication."""
    import probe
    fix_gpt(ctx)
    if probe.cpu()['pac']:
        ctx.log('This processor has pointer authentication: nothing to rewrite'); return
    pac = os.path.join(HERE, 'pac')
    steps = [(0, 'System', ['pacdisk_cache.py', '{m}/System/Library/dyld', '--apply'], 500),
             (0, 'System', ['pacdisk_fips.py', '{m}/System/Library/dyld', '--apply'], 30),
             (0, 'System', ['pacdisk_macho.py', '{m}', '--apply', '--skip', '{m}/System/Library/dyld', '--skip', '{m}/System/Volumes', '--skip', '{m}/private/var/folders'], 700),
             (2, 'Preboot', ['pacdisk_macho.py', '{m}', '--apply', '--skip', '{m}/System/Library/dyld', '--skip', '{m}/System/Volumes', '--skip', '{m}/private/var/folders'], 120),
             (1, 'Data', ['pacdisk_macho.py', '{m}', '--apply', '--skip', '{m}/System/Library/dyld', '--skip', '{m}/System/Volumes', '--skip', '{m}/private/var/folders'], 120)]
    total = sum(s[3] for s in steps); done = 0
    for idx, name, cmd, exp in steps:
        with volume(ctx.img, idx, True) as m:
            run_logged(ctx, i, ['python3', '-I', os.path.join(pac, cmd[0])] + [c.replace('{m}', m) for c in cmd[1:]], exp, cwd=pac,
                       measure=lambda d=done, e=exp: min(0.99, (d + e * 0.5) / total), label='Adapting %s' % name)
        done += exp; ctx.progress(i, done / total, 'Adapting %s' % name)


def kernel(ctx, i):
    """The kernel collection (our XNU linked with Apple's kexts from this macOS's kernelcache) and the trust cache.
    scripts/vm-xnu-rebuild.sh does the work. The build tree records absolute paths (object files, the XNU git worktree), so it is
    bind-mounted at the path it was made at, /home/ubuntu/w/dvm, with this repository at /home/ubuntu/w/poc. MACOS_PACNULL=1 is
    needed on a CPU without pointer authentication (the kernel's FIPS self-test otherwise panics); AMFI_PLATFORM is 27 for 27.2."""
    import probe
    load_image(ctx)
    fw = ctx.root + '/lib/firmware/xnu'	# xnu.ko loads its blobs with request_firmware: names under /lib/firmware (IMAGE=xnu/kc.bin in daysetta.conf)
    if all(os.path.exists(fw + f) for f in ('/kc.bin', '/trustcache-mac.bin')):
        ctx.log('The macOS kernel is already prepared'); _write_conf(ctx); return
    dvm = workdvm(ctx); art = os.path.join(dvm, 'artifacts', TAG); poc = os.path.abspath(os.path.join(HERE, '..', '..'))
    base = '/home/ubuntu/w'; os.makedirs(base + '/dvm', exist_ok=True); os.makedirs('/lib/firmware/xnu', exist_ok=True)
    if os.path.islink(base + '/poc'): os.unlink(base + '/poc')
    if not os.path.exists(base + '/poc'): os.symlink(poc, base + '/poc')
    subprocess.run(['mount', '--bind', dvm, base + '/dvm'], check=True)
    try:
        run_logged(ctx, i, ['bash', base + '/poc/scripts/vm-xnu-rebuild.sh'], 900, cwd=base + '/dvm', label='Linking the macOS kernel',
                   env={'HOME': '/home/ubuntu', 'MACOS_PACNULL': '0' if probe.cpu()['pac'] else '1', 'AMFI_PLATFORM': '27', 'MACOS_TAG': TAG,
                        'PATH': '/usr/lib/llvm-21/bin:' + os.environ.get('PATH', '')})
    finally:
        subprocess.run(['umount', base + '/dvm'])
    os.makedirs(fw, exist_ok=True)
    shutil.copy('/lib/firmware/xnu/kc.bin', fw + '/kc.bin')
    # the trust cache: Droid-VM's bundle (Apple's static trust caches + our kernel), merged into the one module xnu.ko takes
    subprocess.run(['python3', os.path.join(HERE, 'pac/merge-trustcache.py'), os.path.join(art, 'boot/kernel.macho.trustcache'), fw + '/trustcache-mac.bin'], check=True)
    _write_conf(ctx)


def _write_conf(ctx):
    # what the base's boot driver reads (daysetta.conf): the system volume's and the volume group's UUIDs, the names of its firmware blobs
    conf = ctx.root + '/etc/daysetta/daysetta.conf'
    txt = open(conf).read() if os.path.exists(conf) else ''
    txt = re.sub(r'^([A-Z_]+=[^\n#]*?)[ \t]+#.*$', r'\1', txt, flags=re.M)	# no comments after a value: systemd's EnvironmentFile does not strip them
    fw = ctx.root + '/lib/firmware/xnu'
    want = {'ROOT_UUID': ctx.info.get('ROOT_UUID'), 'BOOT_UUID': ctx.info.get('BOOT_UUID'), 'GPU_MODE': ctx.cfg.get('graphics')}
    if os.path.exists(fw + '/kc.bin'): want['IMAGE'] = 'xnu/kc.bin'
    if os.path.exists(fw + '/trustcache-mac.bin'): want['TRUSTCACHE'] = 'xnu/trustcache-mac.bin'
    for k, v in want.items():
        if v: txt = re.sub(r'^%s=.*$' % k, '%s=%s' % (k, v), txt, flags=re.M)
    # the desktop is drawn by the CPU: a 60 Hz display (not the kext's default 120) halves what WindowServer has to compose
    txt = re.sub(r'^(BOOTARGS="[^"\n]*?)"$', lambda m: m.group(0) if 'droidvm-display-hz' in m.group(1) else m.group(1) + ' droidvm-display-hz=60"', txt, flags=re.M)
    open(conf, 'w').write(txt)


def repair_fips(ctx):
    """An installation whose dyld cache was PAC-rewritten without resealing corecrypto's FIPS values panics at boot (cc_fips_test)."""
    import probe
    if probe.cpu()['pac']: return
    load_image(ctx)
    if not os.path.exists(ctx.img): return
    with volume(ctx.img, 0, True) as m:
        p = subprocess.run(['python3', '-I', os.path.join(HERE, 'pac/pacdisk_fips.py'), m + '/System/Library/dyld', '--apply'], capture_output=True, text=True)
        for l in (p.stdout or p.stderr).splitlines(): ctx.log(l)
        if p.returncode: raise RuntimeError('resealing corecrypto failed: ' + (p.stderr or p.stdout)[-300:])


def normalize_conf(ctx):
    load_image(ctx); _write_conf(ctx)
