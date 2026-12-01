#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""DaySetta installer, command line only: plain questions and plain progress lines, works on a serial console or over ssh.

  interactive:  cli.py
  unattended:   cli.py --disk /dev/nvme0n1 --macos-gb 128 --user alice --password SECRET [--full-name "Alice A"] [--graphics full|minimal] [--autologin] --yes
  --demo: nothing is written."""
import argparse, getpass, os, re, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, 'backend'))
import probe, feed, stages, dsinstall

GB = 1024 ** 3
def gb(b): return '%.0f GB' % (b / GB)
def tm(s): return '' if s is None else 'a minute' if s < 90 else '%d min' % round(s / 60) if s < 5400 else '%.1f h' % (s / 3600)


def ask(prompt, default=None, secret=False):
    while True:
        v = (getpass.getpass if secret else input)('%s%s: ' % (prompt, ' [%s]' % default if default not in (None, '') and not secret else ''))
        if v == '' and default is not None: return default
        if v != '' or default == '': return v


def choose(title, items, default=0):
    print('\n' + title)
    for n, (lab, det) in enumerate(items, 1): print('  %d) %s%s' % (n, lab, '   ' + det if det else ''))
    while True:
        v = ask('Choose', str(default + 1))
        if v.isdigit() and 1 <= int(v) <= len(items): return int(v) - 1


def run_install(demo, cfg):
    inst = dsinstall.Install(demo, ''); inst.start(cfg); last = ''; shown = 0
    while True:
        with inst.lock: st = {k: (list(v) if isinstance(v, list) else v) for k, v in inst.state.items()}
        cur = next((s for s in st['stages'] if s['status'] == 'running'), None)
        line = '%3d%%  %s%s  %s' % (round(st['overall'] * 100), cur['label'] if cur else st['phase'], (' - ' + cur['detail']) if cur and cur['detail'] else '', ('(about %s left)' % tm(st['eta_s'])) if st['phase'] == 'running' and st['eta_s'] else '')
        if line != last and (time.time() - shown > 5 or '\r' not in sys.stdout.__class__.__name__): print(line, flush=True); last = line; shown = time.time()
        if st['phase'] == 'done':
            print('\nDone. Remove the installation media and restart (systemctl reboot).')
            if cfg.get('user') and cfg['user'].get('name'): print('Account: %s   Password: %s' % (cfg['user']['name'], cfg['user']['password']))
            return 0
        if st['phase'] in ('error', 'cancelled'): print('\nStopped: %s' % (st['error'] or 'cancelled')); print('\n'.join(st['log'][-10:])); return 1
        time.sleep(2)



def main():
    a = argparse.ArgumentParser(); a.add_argument('--demo', action='store_true'); a.add_argument('--yes', action='store_true')
    a.add_argument('--disk'); a.add_argument('--macos-gb', type=int); a.add_argument('--user'); a.add_argument('--password'); a.add_argument('--full-name')
    a.add_argument('--graphics', choices=('full', 'minimal')); a.add_argument('--autologin', action='store_true'); a.add_argument('--repair', action='store_true'); a.add_argument('--auto', action='store_true'); o = a.parse_args()
    if o.auto or 'dsi.auto' in open('/proc/cmdline').read().split():
        o.auto = True; o.graphics = o.graphics or None
    demo = o.demo or os.environ.get('DSI_DEMO') == '1'
    os.system('clear 2>/dev/null')
    print('DaySetta installer\n')
    p = probe.probe(); pre = stages.preflight(demo); c = p['cpu']
    print('%s, %d cores, %.1f GB memory, %s' % (c['name'], c['cores'], p['memory']['total_mb'] / 1024, 'UEFI' if p['firmware']['uefi'] else 'no UEFI'))
    for f in c['features']: print('  %-34s %s' % (f['label'], 'native' if f['native'] else 'covered: ' + f['cover']))
    for x in p['problems']: print('PROBLEM: ' + x)
    if p['problems']: return 1
    # an earlier installation on one of the disks: repair it (base scripts, settings, boot loader; macOS and its data stay), or go on to a new one
    found = [] if demo else [d for d in probe.disks() if not d['installer_media'] and probe.existing_install(d['path'])]
    if found and (o.repair or not o.yes):
        d0 = next((d for d in found if d['path'] == o.disk), found[0]) if o.disk else found[0]
        print('\nA DaySetta installation is on %s (%s).' % (d0['path'], gb(d0['size'])))
        if o.repair or choose('What now?', [('Repair it', 'updates the boot scripts, settings and boot loader; macOS and your files stay, nothing is erased or downloaded'),
                                            ('Install anew or continue an interrupted install', 'the disk to use is asked next')], 0) == 0:
            return run_install(demo, {'repair': True, 'resume': True, 'disk': d0['path'], 'hostname': 'daysetta'})
    miss = [i for i in pre['items'] if not i['ok'] and i.get('blocking', True)]
    warn = [i for i in pre['items'] if not i['ok'] and not i.get('blocking', True)]
    if miss: print('\nA real installation cannot start; missing: ' + ', '.join('%s (%s)' % (i['name'], i['hint']) for i in miss)); return 1
    for w in warn: print('\nWARNING: %s is not available: %s.' % (w['name'], w['hint']))
    # network
    print('\nWaiting for the network...', flush=True)
    while not probe.network(wait=40)['online']:
        print('\nOffline. Plug in a network cable, or join Wi-Fi with:  nmcli device wifi connect SSID password PASS')
        if o.yes: return 1
        if ask('Press Enter to check again (q to quit)', '') == 'q': return 1
    ips = subprocess.run(['ip', '-4', '-o', 'addr', 'show', 'scope', 'global'], capture_output=True, text=True).stdout.split()
    print('Online. Address: ' + ', '.join(x for x in ips if re.match(r'\d+\.\d+\.\d+\.\d+/', x)))
    # disk
    need = stages.need_gb() * GB
    while True:
        p['disks'] = probe.disks()
        ds = [d for d in p['disks'] if not d['installer_media'] and d['size'] >= need]
        if demo: ds.append({'path': '/dev/demo0', 'size': 512 * GB, 'model': 'Demo SSD', 'bus': 'nvme', 'partitions': []})
        if ds: break
        print('\nNo disk to install on (at least %d GB, not the installer medium). The kernel sees:' % -(-need // GB))
        rows = probe.block_devices(need / GB)
        for r in rows: print('  %-14s %7.1f GB  %-6s %-14s %s' % (r['path'], r['size_gb'], r['bus'] or r['type'], r['model'][:14], r['why'] or 'usable'))
        if not rows: print('  (no block devices at all)')
        print('\nAttach an empty disk or volume of at least %d GB to this machine. On OpenStack an ISO image boots as the CD-ROM and the' % -(-need // GB))
        print('instance gets no other disk: attach a volume (openstack server add volume), or use a flavor with an ephemeral disk.')
        if o.yes: return 1
        if ask('Press Enter to look again (q to quit)', '') == 'q': return 1
        probe.rescan_storage()
    d = next((x for x in ds if x['path'] == o.disk), None) if o.disk else min(ds, key=lambda x: x['size']) if o.auto else ds[choose('Disk to ERASE and install on', [('%s  %s' % (x['path'], gb(x['size'])), '%s %s' % (x['model'], x['bus'])) for x in ds])]
    if not d: print('Disk %s is not usable.' % o.disk); return 1
    resume = False
    if not demo and probe.existing_install(d['path']):
        print('\n%s holds an earlier DaySetta installation (interrupted or finished).' % d['path'])
        resume = o.yes or ask('Continue it, keeping what is already downloaded and built? (Y/n)', 'y').lower().startswith('y')
    mx = stages.macos_range(d['size'] / GB)[1]
    mg = o.macos_gb or (min(mx, 128) if o.auto else 0) or int(ask('Disk size for macOS in GB (%d-%d)' % (stages.MIN_MACOS_GB, mx), str(min(64, mx))))
    # macOS version
    imgs = feed.supported(feed.fetch()); ok = [i for i in imgs if i['tested']]
    if not ok: print('No supported macOS version in the firmware list.'); return 1
    im = ok[0]; print('\nmacOS %s (%s), %s download' % (im['version'], im['build'], gb(im['size'])))
    # account
    if o.auto: o.full_name = o.full_name or 'DaySetta User'; o.user = o.user or 'daysetta'; o.password = o.password or 'daysetta'; o.autologin = True
    full = o.full_name or ask('Full name'); name = o.user or ask('Account name', re.sub(r'[^a-z0-9]', '', full.lower())[:20])
    pw = o.password
    while not pw:
        p1 = ask('Password', secret=True); p2 = ask('Verify', secret=True)
        if p1 == p2 and len(p1) >= 4: pw = p1
        else: print('Passwords differ or are shorter than 4.')
    auto = o.autologin or (not o.user and ask('Log in automatically? (y/N)', 'n').lower().startswith('y'))
    rec = p['recommended_graphics']; g = o.graphics or (rec if o.auto else None) or ('full', 'minimal')[choose('Graphics type (%s)' % p['graphics_reason'], [('Full', 'physical GPU'), ('Minimal', 'virtual GPU or none')], 0 if rec == 'full' else 1)]
    for v in probe.inputs_volumes(): print('\nThe attached volume %s carries the macOS files: they are used instead of a download.' % v)
    cfg = {'resume': resume, 'disk': d['path'], 'macos_gb': mg, 'ipsw': im, 'graphics': g, 'hostname': name + '-mac', 'user': {'full_name': full, 'name': name, 'password': pw, 'autologin': auto}}
    err = stages.validate(cfg)
    if err: print(err); return 1
    if resume: print('\nContinuing on %s (nothing is erased); macOS %s, %d GB; account %s.' % (d['path'], im['version'], mg, name))
    else:
        print('\nDisk %s (%s) will be ERASED; macOS %s, %d GB; account %s.' % (d['path'], gb(d['size']), im['version'], mg, name))
        if not o.yes and ask('Type ERASE to continue', '') != 'ERASE': print('Stopped. Nothing was written.'); return 1
    return run_install(demo, cfg)


if __name__ == '__main__':
    try: sys.exit(main())
    except (KeyboardInterrupt, EOFError): print('\nStopped.'); sys.exit(1)
