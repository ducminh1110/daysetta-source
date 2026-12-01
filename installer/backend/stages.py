# SPDX-License-Identifier: GPL-2.0-only
"""The installer's stages. A real stage does its work with the tools of the live system and reports progress; demo_stage
simulates one. STATUS: the macOS stages (download, restore, account, patch, kernel) wrap the pipeline that built this
project's mac.img (restore.py); they have been run by hand, not yet in sequence through this installer. Preflight refuses a
real run when a tool or the Droid-VM tree is missing."""
import hashlib, json, os, re, shutil, subprocess, sys, time, urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

STAGES = [
    {'id': 'partition', 'label': 'Preparing the disk', 'weight': 2, 'expect_s': 25},
    {'id': 'base', 'label': 'Installing the DaySetta base', 'weight': 6, 'expect_s': 90},
    {'id': 'download', 'label': 'Downloading macOS', 'weight': 20, 'expect_s': 480},
    {'id': 'restore', 'label': 'Installing macOS', 'weight': 25, 'expect_s': 900},
    {'id': 'account', 'label': 'Setting up your account', 'weight': 8, 'expect_s': 600},
    {'id': 'patch', 'label': 'Adapting macOS to this processor', 'weight': 20, 'expect_s': 1500},
    {'id': 'kernel', 'label': 'Preparing the macOS kernel', 'weight': 10, 'expect_s': 900},
    {'id': 'boot', 'label': 'Making the machine start macOS', 'weight': 2, 'expect_s': 20},
    {'id': 'finish', 'label': 'Finishing', 'weight': 1, 'expect_s': 10},
]
RESERVED = {'root', 'daemon', 'nobody', 'admin', 'guest', 'sys', 'mail', 'news', 'ftp', 'www', 'staff', 'wheel', 'operator', 'sshd', 'uucp', 'tty', 'kmem', 'bin'}
MIN_MACOS_GB, ESP_MB, BASE_GB, WORK_GB = 40, 512, 4, 30
INSTALL_PEAK_GB = 56	# the most the installer holds at once: the restore image's parts and their decrypted copies (scratch, ~30) + the data of the macOS image while it is built (~20) + the kernel build tree (~6)


def need_gb():
    """The smallest disk: EFI + base + the install's peak + a little. The macOS image is a sparse file, so its declared size is not added."""
    return ESP_MB / 1024 + BASE_GB + INSTALL_PEAK_GB + 1


def macos_range(size_gb):
    """(smallest, largest) disk size to offer for macOS on a disk of size_gb: the image grows into what the base leaves."""
    return MIN_MACOS_GB, max(MIN_MACOS_GB, int(size_gb - ESP_MB / 1024 - BASE_GB - 2))

IMG = '/var/lib/daysetta/macos.img'	# macOS's disk: a sparse file on the base's ext4 (grows as macOS uses it), as xnulinux runs it today
TARGET = lambda: os.environ.get('DSI_TARGET', '')


class Cancelled(Exception): pass
class StageError(Exception): pass


class Context:
    def __init__(self, inst, cfg, demo):
        self.inst, self.cfg, self.demo = inst, cfg, demo
        self.root = '/target'; self.work = '/target/var/lib/daysetta/work'; self.img = ''; self.info = {}

    def progress(self, idx, frac, detail=''):
        if self.inst.cancel: raise Cancelled()
        self.inst.set(idx, frac, detail)

    def log(self, m): self.inst.log(m)

    def sh(self, cmd, **kw):
        self.inst.log('$ ' + ' '.join(cmd) if isinstance(cmd, list) else '$ ' + cmd)
        p = subprocess.run(cmd, capture_output=True, text=True, **kw)
        if p.returncode: raise StageError('%s failed: %s' % (cmd[0] if isinstance(cmd, list) else cmd, (p.stderr or p.stdout).strip()[-300:]))
        return p.stdout


def validate(cfg):
    u = cfg.get('user') or {}
    if u.get('name') in RESERVED: return 'This account name belongs to macOS itself: choose another.'
    if not re.fullmatch(r'[a-z][a-z0-9_-]{0,30}', u.get('name', '')): return 'The account name must be lowercase letters, digits, - or _ (it starts with a letter).'
    if len(u.get('password', '')) < 4: return 'The password is too short.'
    if cfg.get('graphics') not in ('full', 'minimal'): return 'Choose the graphics type.'
    ip = cfg.get('ipsw') or {}
    if not ip.get('url', '').startswith('https://updates.cdn-apple.com/'): return 'Choose a macOS version.'
    if ip.get('version') != '27.2': return 'This installer builds macOS 27.2 so far (the version its image builder is configured for).'
    if not cfg.get('disk'): return 'Choose a disk.'
    if int(cfg.get('macos_gb', 0)) < MIN_MACOS_GB: return 'macOS needs at least %d GB.' % MIN_MACOS_GB
    return ''


TOOLS = {'sgdisk': 'gdisk', 'mkfs.vfat': 'dosfstools', 'mkfs.ext4': 'e2fsprogs', 'unsquashfs': 'squashfs-tools', 'grub-install': 'grub-efi-arm64',
         'partprobe': 'parted', 'rsync': 'rsync', 'ipsw': 'the ipsw tool (AEA decryption of the restore image)', 'losetup': 'util-linux'}


def preflight(demo):
    items = []
    for t, pkg in TOOLS.items():
        items.append({'name': t, 'ok': shutil.which(t) is not None or demo, 'hint': pkg})
    import restore
    ok, why = restore.available()
    items.append({'name': 'macOS image builder (Droid-VM tree + apfs-rw)', 'ok': ok or demo, 'hint': why or 'ok'})
    live = os.path.exists('/usr/lib/daysetta/base.squashfs')
    items.append({'name': 'DaySetta base image', 'ok': live or demo, 'hint': '/usr/lib/daysetta/base.squashfs'})
    items.append({'name': 'xnulinux modules', 'ok': os.path.exists('/usr/lib/daysetta/xnu.ko') or demo, 'hint': '/usr/lib/daysetta/xnu.ko, fki.ko'})
    # the kernel stage links xnulinux's kernel with Apple's kexts: it needs the kernel build tree and tools, which this image does not carry
    d = restore.dvm_src()
    have_kernel = bool(d) and os.path.exists(os.path.join(d, 'out/k27/xnu/.git')) and (shutil.which('llvm-nm') is not None or os.path.exists('/usr/lib/llvm-21/bin/llvm-nm'))
    items.append({'name': 'kernel build tools (stage "Preparing the macOS kernel")', 'ok': have_kernel or demo,
                  'hint': 'the XNU build tree in the Droid-VM tree (out/k27, out/x12377) and LLVM 21'})
    return {'ready': all(i['ok'] for i in items if i.get('blocking', True)), 'items': items, 'demo': demo}


def part(dev, n):
    return dev + ('p' if re.search(r'\d$', dev) else '') + str(n)


# --------------------------------------------------------------------------------------------------------------------
def demo_stage(ctx, i):
    """Simulate a stage: timed progress with realistic detail text, fast."""
    s = STAGES[i]; steps = 40
    detail = {'partition': 'Creating partitions', 'base': 'Copying files', 'download': 'Downloading restore image (%d GB)', 'extract': 'Decrypting and unpacking',
              'restore': 'Writing the macOS volumes', 'account': 'Creating the account', 'patch': 'Patching executables', 'kernel': 'Linking the kernel', 'boot': 'Writing the boot entry', 'finish': 'Syncing disks'}[s['id']]
    for k in range(steps + 1):
        time.sleep(max(0.05, s['weight'] * 0.02))
        extra = ''
        if s['id'] == 'download':
            gb = ((ctx.cfg.get('ipsw') or {}).get('size') or 25e9) / 1e9; extra = ' — %.1f of %.1f GB' % (gb * k / steps, gb)
        ctx.progress(i, k / steps, (detail % round(((ctx.cfg.get('ipsw') or {}).get('size') or 25e9) / 1e9)) if '%d' in detail else detail + extra)


def cleanup_mounts():
    """Whatever an earlier, interrupted run left mounted: the target tree, the base image, the kernel build tree, loop devices."""
    for l in open('/proc/mounts'):
        f = l.split()
        if f[2] == 'apfs': subprocess.run(['umount', '-l', f[1]], capture_output=True)	# volumes of the macOS image an interrupted run left mounted
    for m in ('/home/ubuntu/w/dvm', '/run/dsi-sq', '/run/dsi-inputs'):
        subprocess.run(['umount', '-l', m], capture_output=True)
    subprocess.run(['umount', '-R', '-l', '/target'], capture_output=True)
    # loop devices over files on the target disk (the macOS image) only: never the live system's own
    for line in subprocess.run(['losetup', '-a'], capture_output=True, text=True).stdout.splitlines():
        if '(/target/' in line: subprocess.run(['losetup', '-d', line.split(':')[0]], capture_output=True)


def ledger(ctx):
    """The stages an installation has completed (a file on the target), so that a resumed run skips exactly those."""
    try: return set(open(ctx.root + '/var/lib/daysetta/install-done').read().split())
    except OSError: return set()


def mark_done(ctx, sid):
    if not os.path.ismount(ctx.root): return
    os.makedirs(ctx.root + '/var/lib/daysetta', exist_ok=True)
    with open(ctx.root + '/var/lib/daysetta/install-done', 'a') as f: f.write(sid + '\n')


def stage_partition(ctx, i):
    """Two partitions: the EFI system partition and one ext4 (the base system, the macOS disk image file, scratch space)."""
    dev = ctx.cfg['disk']
    if ctx.cfg.get('resume'):
        ctx.log('Continuing the earlier installation on %s: the disk is not formatted again' % dev); return
    cleanup_mounts()
    ctx.sh(['sgdisk', '--zap-all', dev])
    ctx.sh(['sgdisk', '-n', '1:0:+%dM' % ESP_MB, '-t', '1:ef00', '-c', '1:DAYSETTA-EFI', dev])
    ctx.sh(['sgdisk', '-n', '2:0:0', '-t', '2:8300', '-c', '2:daysetta-base', dev])
    subprocess.run(['partprobe', dev], capture_output=True); subprocess.run(['udevadm', 'settle', '--timeout=20'], capture_output=True)
    for _ in range(40):	# the partition nodes appear a moment after the table is written
        if os.path.exists(part(dev, 1)) and os.path.exists(part(dev, 2)): break
        time.sleep(0.5)
    else: raise StageError('the new partitions did not appear: %s, %s' % (part(dev, 1), part(dev, 2)))
    ctx.progress(i, 0.5, 'Formatting')
    ctx.sh(['mkfs.vfat', '-F32', '-n', 'DS-BOOT', part(dev, 1)])
    ctx.sh(['mkfs.ext4', '-q', '-F', '-L', 'daysetta-base', part(dev, 2)])


def refresh_base(ctx):
    """A resumed installation keeps its base, but the base's own small files (boot driver, units, modules) come from this installer's image."""
    src = os.environ.get('DSI_LIVE_LIB', '/usr/lib/daysetta'); sysd = os.environ.get('DSI_LIVE_SYSTEMD', '/etc/systemd/system')	# (overridable for a trial)
    dst = ctx.root + '/usr/lib/daysetta'; os.makedirs(dst, exist_ok=True)
    for f in os.listdir(src):
        p = os.path.join(src, f)
        if os.path.isfile(p) and f not in ('base.squashfs',): shutil.copy2(p, os.path.join(dst, f))
    for f in os.listdir(sysd):
        p = os.path.join(sysd, f)
        if f.startswith('daysetta-') and f.endswith('.service') and os.path.isfile(p) and f != 'daysetta-installer.service': shutil.copy2(p, ctx.root + '/etc/systemd/system/' + f)
    d = ctx.root + '/etc/systemd/system/getty@tty2.service.d'; os.makedirs(d, exist_ok=True)
    open(d + '/autologin.conf', 'w').write('[Service]\nExecStart=\nExecStart=-/sbin/agetty --autologin root --noclear %I $TERM\n')
    w = ctx.root + '/etc/systemd/system/sysinit.target.wants'; os.makedirs(w, exist_ok=True)	# the display (boot splash) starts with the base
    if not os.path.lexists(w + '/daysetta-display.service'): os.symlink('/etc/systemd/system/daysetta-display.service', w + '/daysetta-display.service')


def stage_base(ctx, i):
    dev = ctx.cfg['disk']; os.makedirs(ctx.root, exist_ok=True)
    if ctx.cfg.get('resume'): cleanup_mounts()
    ctx.sh(['mount', part(dev, 2), ctx.root]); os.makedirs(ctx.root + '/boot/efi', exist_ok=True)
    ctx.sh(['mount', part(dev, 1), ctx.root + '/boot/efi'])
    os.makedirs(ctx.work, exist_ok=True)
    if ctx.cfg.get('repair'):
        ctx.log('Repairing: the base scripts, modules and settings are refreshed from this installer'); refresh_base(ctx)
        import restore; restore.fix_gpt(ctx); restore.normalize_conf(ctx); restore.repair_fips(ctx); return
    if ctx.cfg.get('resume') and 'base' in ledger(ctx):
        ctx.log('The base system is already on the disk: its own scripts are refreshed from this installer'); refresh_base(ctx); return
    os.makedirs('/run/dsi-sq', exist_ok=True); ctx.sh(['mount', '-t', 'squashfs', '-o', 'ro', '/usr/lib/daysetta/base.squashfs', '/run/dsi-sq'])
    total = int(ctx.sh(['du', '-sb', '/run/dsi-sq']).split()[0]); done = 0
    p = subprocess.Popen(['rsync', '-aHAX', '--info=progress2', '--no-inc-recursive', '/run/dsi-sq/', ctx.root + '/'], stdout=subprocess.PIPE, text=True, bufsize=1)
    for line in p.stdout:
        m = re.search(r'^\s*([\d,]+)\s+(\d+)%', line)
        if m: ctx.progress(i, int(m.group(2)) / 100.0, 'Copying files')
    if p.wait(): raise StageError('rsync failed')
    ctx.sh(['umount', '/run/dsi-sq'])
    # the base's file systems (its fstab is the debootstrap placeholder: without an entry for / the root stays read-only)
    open(ctx.root + '/etc/fstab', 'w').write('LABEL=daysetta-base\t/\text4\tdefaults,noatime\t0\t1\nPARTLABEL=DAYSETTA-EFI\t/boot/efi\tvfat\tumask=0077,nofail\t0\t2\n')
    open(ctx.root + '/etc/hostname', 'w').write(ctx.cfg.get('hostname', 'daysetta') + '\n')
    # the rescue console (tty2, shown only when macOS did not start) logs in as root without a password: the root account is locked otherwise
    d = ctx.root + '/etc/systemd/system/getty@tty2.service.d'; os.makedirs(d, exist_ok=True)
    open(d + '/autologin.conf', 'w').write('[Service]\nExecStart=\nExecStart=-/sbin/agetty --autologin root --noclear %I $TERM\n')


def stage_download(ctx, i):
    import restore; restore.fetch_inputs(ctx, i)


def stage_restore(ctx, i):
    import restore; restore.build_container(ctx, i)


def stage_account(ctx, i):
    import restore; restore.account(ctx, i)


def stage_patch(ctx, i):
    import restore; restore.adapt(ctx, i)


def stage_kernel(ctx, i):
    import restore; restore.kernel(ctx, i)


def splash_png(path, w=1280, h=800):
    """The boot mark GRUB shows while Linux starts: a planet and its tilted orbit on black, the same drawing and place as base/daysetta-display.c's
    splash (which takes over once Linux is up), so that the hand-over is not seen. A grayscale PNG."""
    import zlib, struct
    rows = [bytearray(w) for _ in range(h)]
    cx, cy, R = w // 2, h // 2 - h // 14, h // 9; T = R // 8 + 1
    ca, sa, ea, eb, pr, th = 0.9397, -0.3420, R * 1.15, R * 0.42, R * 0.62, 0.085
    for y in range(cy - R - 2, cy + R + 3):
        for x in range(cx - R - 2 - R // 6, cx + R + 3 + R // 6):
            dx, dy = x - cx, y - cy; u = dx * ca + dy * sa; v = -dx * sa + dy * ca
            e = (u / ea) ** 2 + (v / eb) ** 2; d2 = dx * dx + dy * dy
            if d2 <= pr * pr or (e <= 1.0 and e >= (1 - th * 2) ** 2 and not (v < 0 and d2 <= (pr + T) ** 2)):
                if 0 <= x < w and 0 <= y < h: rows[y][x] = 238
    bw = w // 8; bx = cx - bw // 2; by = cy + R + h // 10
    for y in range(by, by + 4):
        for x in range(bx, bx + bw): rows[y][x] = 60
    raw = b''.join(b'\x00' + bytes(r) for r in rows)
    def chunk(t, d): return struct.pack('>I', len(d)) + t + d + struct.pack('>I', zlib.crc32(t + d) & 0xffffffff)
    open(path, 'wb').write(b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 0, 0, 0, 0)) + chunk(b'IDAT', zlib.compress(raw, 9)) + chunk(b'IEND', b''))


def stage_boot(ctx, i):
    """GRUB (hidden, quiet) and the memory split for this machine: Linux gets mem=, the rest of the RAM is fki's carve-out."""
    carve = ctx.sh(['python3', os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'base', 'daysetta-carve')]).split()
    kv = dict(x.split('=', 1) for x in carve)
    conf = ctx.root + '/etc/daysetta/daysetta.conf'; txt = open(conf).read()
    for k in ('CARVE_BASE', 'CARVE_MB'):
        txt = re.sub(r'^%s=.*$' % k, '%s=%s' % (k, kv[k]), txt, flags=re.M)
    open(conf, 'w').write(txt)
    ctx.sh(['grub-install', '--target=arm64-efi', '--no-uefi-secure-boot', '--efi-directory=' + ctx.root + '/boot/efi', '--boot-directory=' + ctx.root + '/boot', '--removable', '--no-nvram'])
    os.makedirs(ctx.root + '/boot/grub', exist_ok=True); splash_png(ctx.root + '/boot/grub/splash.png')
    open(ctx.root + '/boot/grub/grub.cfg', 'w').write(
        'set timeout=0\nset default=0\ninsmod all_video\ninsmod gfxterm\ninsmod png\nset gfxmode=auto\nset gfxpayload=keep\nterminal_output gfxterm\nbackground_image /boot/grub/splash.png\nmenuentry "DaySetta" {\n  search --no-floppy --label daysetta-base --set=root\n'
        '  linux /boot/vmlinuz root=LABEL=daysetta-base rw quiet loglevel=0 console=tty3 consoleblank=0 vt.global_cursor_default=0 mem=%s nokaslr log_buf_len=128M\n  initrd /boot/initrd.img\n}\n' % kv['LINUX_MEM'])


def stage_finish(ctx, i):
    ctx.sh(['sync'])
    if not ctx.cfg.get('repair'): shutil.rmtree(ctx.work, ignore_errors=True)	# the scratch space is given back
    for m in (ctx.root + '/boot/efi', ctx.root):
        subprocess.run(['umount', m], capture_output=True)
