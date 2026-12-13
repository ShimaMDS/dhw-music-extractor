"""Print a DHW music manifest (from extract_dmc5_music.py) in a readable form. Usage: python -I summarize_manifest.py manifest.json"""
import json
import sys

m = json.load(open(sys.argv[1], encoding='utf-8'))
N = m['nodes']
role = {}
st = m['states']
for k in ('pre_combat', 'outro', 'off', 'silence'):
    if st.get(k):
        role.setdefault(str(st[k]), []).append(k)
for r, nid in st['combat_by_rank'].items():
    role.setdefault(str(nid), []).append(r)
if 'riser' in m:
    for r, nid in m['riser']['on_by_rank'].items():
        role.setdefault(str(nid), []).append('riser:' + r)
    if m['riser'].get('off'):
        role.setdefault(str(m['riser']['off']), []).append('riser:off')


def name(nid):
    if nid in (-1, None):
        return 'any'
    s = str(nid)
    n = N.get(s)
    r = ','.join(role.get(s, [])) or (n['type'] if n else '?')
    if n and n.get('silent'):
        r += '(silent)'
    return '%s[%s]' % (s, r)


def curve(c):
    return ' '.join('%g:%.2f' % (x, g) for x, g, _ in c['curve_gain'])


mt = m['switch']['meter']
print('%s - %s (%s), %s/%s' % (m['theme'], m['title'], m['character'], m['source']['bank'], m['source']['event']))
print('meter: %.3f bpm, %d/%d, bar %.1f ms, grid %.1f ms' % (mt['tempo'], mt['beats_per_bar'], mt['beat_value'],
      60000.0 / mt['tempo'] * mt['beats_per_bar'], mt['grid_ms']))
print('pre_combat=%s outro=%s off=%s' % (name(st.get('pre_combat')), name(st.get('outro')), name(st.get('off'))))
print('combat by rank:', ', '.join('%s->%s' % (r, st['combat_by_rank'].get(r)) for r in m['rank_names']))
if 'riser' in m:
    print('riser on by rank:', ', '.join('%s->%s' % (r, m['riser']['on_by_rank'].get(r)) for r in m['rank_names']),
          ' off->', m['riser'].get('off'))


def items(its, d=0):
    for it in its:
        if it.get('segment'):
            s = N.get(str(it['segment']))
            print('    ' + '  ' * d + 'seg %s x%s  dur %.0f entry %.0f exit %.0f cues %s, %d stems' % (
                it['segment'], it['loop'] or 'inf', s['duration_ms'], s['entry_ms'], s['exit_ms'],
                [round(c) for c in s['cues_ms']], len([x for x in s['stems'] if x.get('clips')])))
        else:
            print('    ' + '  ' * d + '%s x%s (item %s)' % (it['mode'], it['loop'] or 'inf', it['item_id']))
            items(it['children'], d + 1)


for nid, n in N.items():
    if n['type'] == 'playlist' and not n['silent']:
        print('\nPLAYLIST %s vol %+.1f dB' % (name(int(nid)), n['volume_db']))
        for c in n['rtpc']:
            print('   playlist RTPC %s: %s' % (c['param'], curve(c)))
        items(n['items'])
        curves = {}
        for it_nid, s in N.items():
            pass
for nid, n in N.items():
    if n['type'] == 'segment' and not n['silent']:
        stems = [x for x in n['stems'] if x.get('clips')]
        desc = []
        for x in stems:
            c = ' rtpc[%s]' % '; '.join(curve(c) for c in x['rtpc']) if x['rtpc'] else ''
            desc.append('src %s %+.1fdB%s%s' % (x['sources'], x['volume_db'], ' loop' if x['loop_prop'] is not None else '', c))
        print('SEG %s %.0f ms vol %+.1f: %s' % (name(int(nid)), n['duration_ms'], n['volume_db'], ' | '.join(desc)))


def rules(rs, title):
    print('\n' + title)
    for r in rs:
        ts = r['transition_segment']
        print('  %s -> %s: %s, out %d ms (%s, off %d), in %d ms, entry %s%s%s' % (
            '/'.join(name(x) for x in r['src']), '/'.join(name(x) for x in r['dst']), r['src_sync'],
            r['fade_out']['time_ms'], r['fade_out']['curve'], r['fade_out']['offset_ms'], r['fade_in']['time_ms'],
            r['dst_entry'], ', jump to item %s' % r['jump_to_item'] if r['jump_to_item'] else '',
            ', via segment %s' % ts['segment'] if ts else ''))


rules(m['switch']['rules'], 'SWITCH RULES')
if 'riser' in m:
    rules(m['riser']['rules'], 'RISER RULES')
for nid, n in N.items():
    if n['type'] == 'playlist' and not n['silent'] and n['rules']:
        rules(n['rules'], 'PLAYLIST %s RULES' % nid)
if m['notes']:
    print('\nnotes:', *m['notes'], sep='\n  ')
