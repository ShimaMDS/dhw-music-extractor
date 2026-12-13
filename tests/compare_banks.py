"""Acceptance test for extractor/wwise_bnk.py: our own bank reader must give the same model as wwiser's XML.

    py -3.14 -I tests\\compare_banks.py [--dmc5 DIR] [--wwiser PYZ] [--work DIR] [--banks a,b,...]

For each music bank (read from DMC5's paks) it loads the bank twice, through wwiser's XML (`Bank`, wwiser run in a
scratch folder) and through `BinBank`, and checks:
  * both banks hold the same object ids and kinds,
  * for every theme in THEMES that lives in the bank (and its riser): `walk()` gives `==` node dicts,
    and `build_manifest` gives manifests that are equal as `json.dumps(sort_keys=True)`,
  * the same `walk()` equality for the target of every event in the bank (a stronger check than the themes).
Prints `ok <bank>` per bank; on a difference prints the first differing field and exits with 1.
Nothing is written into the DMC5 folder. wwiser's .bnk / .xml files stay in --work (default: a temp folder that is
removed at the end); with --work they are reused on the next run.
"""
import argparse
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'extractor'))     # python -I does not put the script folder on sys.path

import extract_dmc5_music as E     # noqa: E402
import locate                      # noqa: E402
from wwise_bnk import BinBank      # noqa: E402

# the dev repo next to this one (.claude\dhw) holds the downloaded wwiser
DEV_WWISER = os.path.normpath(os.path.join(HERE, '..', '..', 'dhw', 'native', 'third_party', 'wwiser-dl', 'wwiser.pyz'))

BANKS = ['bgm_ingame', 'bgm_dlc_set_01', 'bgm_dlc_set_02', 'bgm_dlc_set_03', 'bgm_dlc_set_04', 'bgm_dlc_set_05_bst']
EXTRA_BANKS = ['bgm_m20_boss']      # Silver Bullet's bank: tested too when this DMC5 has it


class Diff(Exception):
    pass


def first_diff(a, b, path='$'):
    """Path and values of the first difference between two JSON-like structures, or None."""
    if type(a) is not type(b):
        return '%s: type %s vs %s (%r vs %r)' % (path, type(a).__name__, type(b).__name__, a, b)
    if isinstance(a, dict):
        for k in sorted(set(a) | set(b), key=str):
            if k not in a:
                return '%s.%s: only in the BinBank (%r)' % (path, k, b[k])
            if k not in b:
                return '%s.%s: only in the XML bank (%r)' % (path, k, a[k])
            d = first_diff(a[k], b[k], '%s.%s' % (path, k))
            if d:
                return d
        return None
    if isinstance(a, (list, tuple)):
        for i, (x, y) in enumerate(zip(a, b)):
            d = first_diff(x, y, '%s[%d]' % (path, i))
            if d:
                return d
        if len(a) != len(b):
            return '%s: length %d (XML) vs %d (BinBank)' % (path, len(a), len(b))
        return None
    if a != b:
        return '%s: %r (XML) vs %r (BinBank)' % (path, a, b)
    return None


def load_xml_bank(name, bnk, work):
    """wwiser dump of the bank in `work` (reused when the XML is already there), loaded as the XML `Bank`."""
    xml = os.path.join(work, name + '.xml')
    if not os.path.isfile(xml):
        with open(os.path.join(work, name + '.bnk'), 'wb') as f:
            f.write(bnk)
        E.run_quiet([sys.executable, '-I', ARGS.wwiser, '-d', 'xml', '-dn', name, name + '.bnk'], work)
    return E.Bank(xml)


def check(cond_diff, what):
    if cond_diff:
        raise Diff('%s: %s' % (what, cond_diff))


def compare_walk(xb, bb, root_id, what):
    """Walk the same node on both banks (nodes accumulate on each) and compare every node reached."""
    xb.walk(root_id)
    bb.walk(root_id)
    check(first_diff(sorted(xb.nodes), sorted(bb.nodes)), what + ' node ids')
    for i in sorted(xb.nodes):
        check(first_diff(xb.nodes[i], bb.nodes[i]), '%s node %d' % (what, i))


def compare_bank(name, ps):
    bnk = ps.read(E.bnk_path(name))
    xb, bb = load_xml_bank(name, bnk, ARGS.work), BinBank(bnk)
    check(first_diff({i: xb.kind(i) for i in xb.objs}, {i: bb.kind(i) for i in bb.objs}), 'object kinds')
    check(first_diff(sorted(xb.events()), sorted(bb.events())), 'event ids')
    n_themes = 0
    for tid, info in E.THEMES.items():
        if info.get('bank') != name:
            continue
        ev = E.fnv1(info['event'])
        if ev not in xb.objs:
            print('  skip %s: event %s is not in this bank' % (tid, info['event']))
            continue
        tgt = {}
        for key, ev_name in (('switch', info['event']), ('riser', info['riser'])):
            if ev_name:
                a, b = xb.event_target(E.fnv1(ev_name)), bb.event_target(E.fnv1(ev_name))
                check(first_diff(a, b), '%s %s target' % (tid, key))
                tgt[key] = a
                compare_walk(xb, bb, a, '%s %s' % (tid, key))
        mx = E.build_manifest(xb, tid, info, tgt['switch'], tgt.get('riser'))
        mb = E.build_manifest(bb, tid, info, tgt['switch'], tgt.get('riser'))
        sx, sb = json.dumps(mx, sort_keys=True), json.dumps(mb, sort_keys=True)
        if sx != sb:
            raise Diff('%s manifest: %s' % (tid, first_diff(mx, mb)))
        n_themes += 1
    n_events = 0
    for ev in sorted(xb.events()):                      # every event of the bank, not just the catalogue's
        try:
            a = xb.event_target(ev)
        except KeyError:
            check(None if _raises(bb.event_target, ev) else 'event %d: XML has no target but BinBank does' % ev,
                  'event targets')
            continue
        check(first_diff(a, bb.event_target(ev)), 'event %d target' % ev)
        compare_walk(xb, bb, a, 'event %d' % ev)
        n_events += 1
    return n_themes, n_events, len(bb.objs), len(bb.nodes)


def _raises(fn, *args):
    try:
        fn(*args)
    except KeyError:
        return True
    return False


def main():
    global ARGS
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--dmc5', default=locate.find_dmc5(), help='DMC5 folder (default: found through Steam)')
    ap.add_argument('--wwiser', default=DEV_WWISER, help='wwiser.pyz (dev only: the reference for the comparison)')
    ap.add_argument('--work', help='scratch folder for the wwiser dumps (kept and reused); default: a temp folder')
    ap.add_argument('--banks', help='comma-separated bank names (default: the five DLC / in-game banks + m20)')
    ARGS = ap.parse_args()
    if not ARGS.dmc5:
        ap.error('DMC5 not found through Steam: give --dmc5')
    if not os.path.isfile(ARGS.wwiser):
        ap.error('wwiser not found: %s' % ARGS.wwiser)
    own_work = ARGS.work is None
    ARGS.work = ARGS.work or tempfile.mkdtemp(prefix='dhw_cmp_')
    os.makedirs(ARGS.work, exist_ok=True)
    ps = E.PakSet(ARGS.dmc5)
    banks = ARGS.banks.split(',') if ARGS.banks else BANKS + EXTRA_BANKS
    failed = 0
    try:
        for name in banks:
            if not ps.has(E.bnk_path(name)):
                if name in EXTRA_BANKS:
                    print('skip %s (not in this DMC5)' % name)
                    continue
                print('FAIL %s: bank not found in the DMC5 paks' % name)
                failed += 1
                continue
            try:
                themes, events, objs, nodes = compare_bank(name, ps)
            except Diff as e:
                print('FAIL %s: %s' % (name, e))
                failed += 1
                continue
            print('ok %s  (%d objects, %d themes, %d events walked, %d nodes compared)' %
                  (name, objs, themes, events, nodes))
    finally:
        if own_work:
            shutil.rmtree(ARGS.work, ignore_errors=True)
    print('all banks equal' if not failed else '%d bank(s) differ' % failed)
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
