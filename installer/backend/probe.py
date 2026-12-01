# SPDX-License-Identifier: GPL-2.0-only
"""What this machine is: CPU and the ISA features macOS wants (PAC and friends), memory, GPUs, disks, network."""
import glob, json, os, re, subprocess


def _run(cmd, t=10):
    try: return subprocess.run(cmd, capture_output=True, text=True, timeout=t).stdout
    except Exception: return ''


VIRTUAL_GPU_DRIVERS = {'virtio-pci', 'virtio_gpu', 'bochs-drm', 'bochs', 'qxl', 'cirrus', 'cirrus-qemu', 'vmwgfx', 'simpledrm', 'vboxvideo',
                       'hyperv_drm', 'ast', 'mgag200', 'efifb', 'simple-framebuffer'}
CPU_NAMES = {('0x41', '0xd0c'): 'Arm Neoverse-N1', ('0x41', '0xd40'): 'Arm Neoverse-V1', ('0x41', '0xd49'): 'Arm Neoverse-N2',
             ('0x41', '0xd4f'): 'Arm Neoverse-V2', ('0x41', '0xd08'): 'Arm Cortex-A72', ('0x41', '0xd05'): 'Arm Cortex-A55',
             ('0x41', '0xd0b'): 'Arm Cortex-A76', ('0x41', '0xd44'): 'Arm Cortex-X1', ('0x41', '0xd4a'): 'Arm Neoverse-E1',
             ('0x61', ''): 'Apple silicon', ('0x51', ''): 'Qualcomm', ('0x46', ''): 'Fujitsu', ('0xc0', ''): 'Ampere'}


def cpu():
    txt = open('/proc/cpuinfo').read()
    feats = set((re.search(r'^(?:Features|flags)\s*:\s*(.*)$', txt, re.M) or [None, ''])[1].split())
    impl = (re.search(r'CPU implementer\s*:\s*(\S+)', txt) or [0, ''])[1]
    part = (re.search(r'CPU part\s*:\s*(\S+)', txt) or [0, ''])[1]
    name = CPU_NAMES.get((impl, part)) or CPU_NAMES.get((impl, '')) or 'implementer %s part %s' % (impl, part)
    f = lambda *n: any(x in feats for x in n)
    caps = [  # (key, label, present, how it is covered when missing)
        ('pac', 'Pointer authentication (PAC)', f('paca', 'pacg'), 'pacnull: PAC instructions become identity operations at install time'),
        ('frint', 'FRINT32/64 (JavaScriptCore)', f('frint'), 'emulated in the kernel at the first use'),
        ('sha512', 'SHA-512 instructions (BoringSSL)', f('sha512'), 'emulated in the kernel at the first use'),
        ('sha3', 'SHA-3 instructions', f('sha3'), 'emulated in the kernel at the first use'),
        ('flagm', 'FlagM (CFINV, XAFLAG)', f('flagm'), 'emulated in the kernel at the first use'),
        ('lrcpc2', 'LRCPC2 (LDAPUR)', f('ilrcpc'), 'emulated in the kernel at the first use'),
        ('jscvt', 'JSCVT (FJCVTZS)', f('jscvt'), 'emulated in the kernel at the first use'),
    ]
    return {'name': name, 'cores': os.cpu_count(), 'arch': os.uname().machine, 'is_arm64': os.uname().machine in ('aarch64', 'arm64'),
            'features': [{'key': k, 'label': l, 'native': p, 'cover': '' if p else c} for k, l, p, c in caps],
            'pac': f('paca', 'pacg')}


def memory():
    m = {k: int(v.split()[0]) // 1024 for k, v in (l.split(':', 1) for l in open('/proc/meminfo'))}
    return {'total_mb': m['MemTotal']}


def gpus():
    out = []
    for c in sorted(glob.glob('/sys/class/drm/card[0-9]')):
        drv = os.path.basename(os.path.realpath(c + '/device/driver')) if os.path.exists(c + '/device/driver') else ''
        pci = os.path.basename(os.path.realpath(c + '/device'))
        name = ''
        if re.match(r'[0-9a-f]{4}:', pci):
            name = _run(['lspci', '-s', pci[5:], '-mm']).strip().replace('"', '')[:90] or ''
        out.append({'card': os.path.basename(c), 'driver': drv, 'virtual': drv in VIRTUAL_GPU_DRIVERS, 'name': name or drv})
    return out


def disks():
    try: j = json.loads(_run(['lsblk', '-J', '-b', '-o', 'NAME,PATH,SIZE,TYPE,MODEL,TRAN,RM,RO,MOUNTPOINTS,PTTYPE,FSTYPE,LABEL']) or '{}')
    except ValueError: return []
    live = ''
    for l in open('/proc/mounts'):
        p = l.split()
        if p[1] in ('/run/live/medium', '/cdrom', '/'): live += ' ' + p[0]
    res = []
    for d in j.get('blockdevices', []):
        if d.get('type') != 'disk' or d.get('ro') or d['name'].startswith(('loop', 'zram', 'ram', 'sr', 'fd')) or d.get('label') == 'DAYSETTA-MACOS': continue
        parts = d.get('children') or []
        busy = any(any(m for m in (c.get('mountpoints') or []) if m and m in ('/run/live/medium', '/cdrom', '/', '/run/live/rootfs')) for c in parts) or any(
            (c.get('path') or '') in live.split() for c in parts)
        res.append({'path': d['path'], 'size': int(d['size']), 'model': (d.get('model') or '').strip(), 'bus': d.get('tran') or '', 'removable': bool(d.get('rm')),
                    'table': d.get('pttype') or '', 'partitions': [{'path': c['path'], 'size': int(c['size']), 'fs': c.get('fstype') or '', 'label': c.get('label') or ''} for c in parts],
                    'installer_media': busy})
    return res


def rescan_storage():
    """Load the storage drivers that are modules (the virtio ones are built into the kernel) and let udev find new disks."""
    for m in ('virtio_blk', 'virtio_scsi', 'nvme', 'ahci', 'sd_mod', 'sr_mod', 'usb_storage', 'uas', 'mmc_block', 'mpt3sas', 'megaraid_sas', 'hv_storvsc', 'vmw_pvscsi'):
        _run(['modprobe', '-q', m], 20)
    _run(['udevadm', 'trigger', '--subsystem-match=block', '--action=add'], 20)
    _run(['udevadm', 'settle', '--timeout=15'], 20)


def block_devices(need_gb=0):
    """Every block device the kernel shows, with the reason it can or cannot be the target: for a message that says what was found."""
    try: j = json.loads(_run(['lsblk', '-J', '-b', '-o', 'NAME,PATH,SIZE,TYPE,MODEL,TRAN,RO,MOUNTPOINTS,FSTYPE,LABEL']) or '{}')
    except ValueError: return []
    media = {d['path'] for d in disks() if d['installer_media']}
    rows = []
    for d in j.get('blockdevices', []):
        if d['name'].startswith(('loop', 'zram', 'ram')): continue
        gb = int(d['size']) / (1 << 30); why = ''
        if d.get('type') == 'rom' or d['name'].startswith('sr'): why = 'CD-ROM (the installer image, not a disk to install on)'
        elif d.get('ro'): why = 'read-only'
        elif d['path'] in media: why = 'this is the disk the installer was started from'
        elif need_gb and gb < need_gb: why = 'too small (%.0f GB, at least %.0f GB needed)' % (gb, need_gb)
        rows.append({'path': d['path'], 'size_gb': round(gb, 1), 'type': d.get('type'), 'model': (d.get('model') or '').strip(), 'bus': d.get('tran') or '',
                     'fs': d.get('fstype') or '', 'label': d.get('label') or '', 'usable': not why, 'why': why})
    return rows


def partition_node(dev, n):
    return dev + ('p' if re.search(r'\d$', dev) else '') + str(n)


def existing_install(dev):
    """Does this disk hold an installation of ours (the EFI and base partitions the installer makes)? Then an interrupted run can continue."""
    def label(path): return _run(['blkid', '-s', 'LABEL', '-o', 'value', path]).strip()
    return label(partition_node(dev, 1)) in ('DAYSETTA', 'DS-BOOT') and label(partition_node(dev, 2)) == 'daysetta-base'


INPUTS_LABEL = 'DAYSETTA-MACOS'


def inputs_volumes():
    """Block devices labelled DAYSETTA-MACOS: a volume that carries the restore image's members (tools/openstack/make-inputs-volume.py)."""
    try: j = json.loads(_run(['lsblk', '-J', '-o', 'PATH,LABEL,FSTYPE,SIZE,TYPE']) or '{}')
    except ValueError: return []
    out = []
    def walk(nodes):
        for n in nodes:
            if n.get('label') == INPUTS_LABEL: out.append(n['path'])
            walk(n.get('children') or [])
    walk(j.get('blockdevices', []))
    return out


def network(wait=0):
    """Online = this machine can really reach the internet. NetworkManager needs a few seconds after boot for DHCP, so wait
    (nm-online) up to `wait` seconds, then test: a default route AND a TCP connection to Apple's download host (or a public
    resolver when DNS is not up yet). A default route alone says nothing about DNS or a captive network."""
    import socket
    if wait:
        _run(['nm-online', '-q', '-t', str(int(wait))], wait + 5)
    route = _run(['ip', '-4', 'route', 'show', 'default']).strip() != ''
    online = False
    for host, port in (('updates.cdn-apple.com', 443), ('1.1.1.1', 443), ('8.8.8.8', 53)):
        try:
            socket.create_connection((host, port), timeout=4).close(); online = True; break
        except OSError:
            continue
    return {'online': online, 'route': route, 'wifi': bool(glob.glob('/sys/class/net/*/wireless'))}


def firmware():
    return {'uefi': os.path.isdir('/sys/firmware/efi')}


def recommend(g):
    """Graphics type: full for a physical GPU with a render node, minimal for a virtual GPU or none."""
    phys = [x for x in g if not x['virtual'] and os.path.exists('/dev/dri/renderD%d' % (128 + int(x['card'][-1])))]
    return ('full', 'A physical GPU was found: %s' % phys[0]['name']) if phys else ('minimal', 'No physical GPU found (a virtual GPU or none): macOS draws on the CPU')


def probe():
    c, g = cpu(), gpus()
    mode, why = recommend(g)
    problems = []
    if not c['is_arm64']: problems.append('This machine is not 64-bit ARM: macOS for Apple silicon cannot run on it.')
    if memory()['total_mb'] < 4000: problems.append('At least 4 GB of memory is needed (8 GB or more is recommended).')
    if not firmware()['uefi']: problems.append('Not booted in UEFI mode.')
    return {'cpu': c, 'memory': memory(), 'gpus': g, 'disks': disks(), 'network': network(), 'firmware': firmware(),
            'recommended_graphics': mode, 'graphics_reason': why, 'problems': problems}


if __name__ == '__main__':
    print(json.dumps(probe(), indent=1))
