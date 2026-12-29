"""Devil Hunter - Wilds (B4): extract DMC5 battle music from the player's own DMC5 install as stems + manifest.

The engine behind `dhw_music.py` (the friendly front end). Run with `python -I` (3.14 has zstd built in).

    python -I extract_dmc5_music.py --list                  every battle track in the install: type, length, size
    python -I extract_dmc5_music.py --theme ID              one track (the 4 character themes, Vergil's rank-driven Bury the Light `vm`,
                                                            the jukebox tracks; ids from --list)
    python -I extract_dmc5_music.py --all-battle [--force]  every present track, skipping finished ones
    common: [--dmc5 DIR] [--out DIR] [--format ogg|flac] [--quality 6] [--structure-only] [--keep-work]
            [--vgmstream EXE] [--oggenc EXE]
    dev only: [--wwiser PYZ]   read the banks through wwiser's XML dump instead of our own reader (the comparison test)

Manifests have `type` "dynamic" (rank-driven: DMC5's character themes) or "straight" (intro + loop: Bury the Light
and every jukebox / DLC track).

What it does, read-only on DMC5 (never writes into the DMC5 folder or any .pak):
 1. reads the music bank (`natives/x64/sound/wwise/<bank>.bnk.2.x64`) and its streamed package
    (`natives/x64/streaming/sound/wwise/<bank>.pck.3.x64`) out of re_chunk_000.pak + patches + DLC paks (KPKA v4);
 2. reads the bank with our own Wwise reader (wwise_bnk.py) and builds the theme's music tree from it: the event's Music Switch (states bgm_battle x BGM_SRANK), its playlists,
    segments (duration, entry / exit / user cues), tracks (clips, trims, loops, fades, BGM_SRANK_PARAM curves) and
    every transition rule; the same for the theme's "infinite riser" switch (BGM_RISER_CONTROL x BGM_SRANK);
 3. decodes each referenced WEM (from the .pck, or the bank's DIDX) with vgmstream-cli (the decoded length is checked
    against the bank), renders every track of every segment to one stem on the segment's own timeline (0 = segment
    start, length = segment duration; clips placed with their play-at / trim / loop, clip fades baked in, overlapping
    clips mixed), encodes it with dhw_oggenc (Ogg Vorbis, or FLAC), checks the length and records its loudness;
 4. writes manifest.json (see docs/manifest-format.md), with the loudness gain, next to the stems in
    <out>/<theme>/, default reframework/data/DevilHunterWilds/music/<theme>/. All of it is built in a temporary sibling
    folder and swapped in at the end.

Nothing from DMC5 is shipped with the mod: the player runs this on their own install.
"""
import argparse
import array
import glob
import json
import math
import operator
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import wave
import xml.etree.ElementTree as ET
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:               # python -I does not put the script's folder on sys.path
    sys.path.insert(0, HERE)

import locate        # noqa: E402  (paths of DMC5, Wilds and the helper tools)
import normalize_music   # noqa: E402  (the track's loudness gain)
import stemcheck     # noqa: E402  (dhw_oggenc runner + Ogg / FLAC length checks)
from wwise_bnk import BinBank   # noqa: E402  (our own Wwise bank reader)

# theme -> where it lives. Event / switch ids are FNV-1 hashes of these names (checked against the banks).
# conf = how sure the title is (the bank / event location itself is read from the game, not guessed).
THEMES = {
    'nero':   dict(title='Devil Trigger', who='DMC5 / Nero combat', bank='bgm_ingame', event='play_n_battle',
                   riser='play_n_infinite_riser', conf='certain (event name)'),
    'dante':  dict(title='Subhuman', who='DMC5 / Dante combat', bank='bgm_ingame', event='play_d_battle',
                   riser='play_d_infinite_riser', conf='certain (event name)'),
    'v':      dict(title='Crimson Cloud', who='DMC5 / V combat', bank='bgm_ingame', event='play_v_battle',
                   riser='play_v_infinite_riser', conf='certain (event name)'),
    # 4th rank-driven theme in bgm_ingame: Vergil's rank-driven Bury the Light (Special Edition's playable Vergil; "vm" =
    # Vergil mode). It was first taken for Silver Bullet (Mission 20), but that fight plays another event (3630513554,
    # probably play_m20_boss_bgm); identified by ear, 2026-12-13.
    'vm':     dict(title='Bury the Light (rank-driven)', who='Vergil', bank='bgm_ingame', event='play_vm_battle',
                   riser='play_vm_infinite_riser', conf='certain (by ear)'),
    # Silver Bullet: the M20 Nero vs Vergil boss track. Not rank-driven: one Music Switch on the state group bgm_boss,
    # driven by the fight's phase. phase_group = that state group; phase_states = phase -> state name(s) (the first
    # name that resolves in the decision tree wins; 'start' is also the pre-combat / low-rank music).
    'silver_bullet': dict(title='Silver Bullet', who='Nero vs Vergil (M20)', bank='bgm_m20_boss',
                          event='play_m20_boss_bgm', riser=None,
                          conf='~85% (M20 Vergil fight, boss mode; bank data)',
                          phase_group='bgm_boss',
                          phase_states=dict(start=['EM6000_BAT_START', 'EM6000_INTRO_M20'], dt=['EM6000_DT_M20'],
                                            rush=['EM6000_RUSH_M20'], end=['EM6000_BAT_END'], silence=['silence'])),
}
# DMC5's battle-track list (message file battletracks.msg: BattleTracks_menu_0030 .. 0190, after the three character
# themes 0000-0020) in order = jukebox numbers 01..17. The events play_jukebox_NN_battle sit in the DLC packs in
# groups of three (set_01 = 01-03 .. set_04 = 10-12), which matches the list's grouping by source game (DMC1, DMC2,
# DMC3, DMC4). set_05_bst = 13-16 = the list's Special Edition entries without its first one: Bury the Light is not a
# jukebox event, it only exists as the rank-driven play_vm_battle (`vm`). Matched 2026-12-29 against the official
# soundtrack "Vergil's Rebirth Sound Selection" (0.91-0.99, every other song below 0.52). Up to 0.1.2 the four titles were
# one place off; the ids are folder names and keep their old, wrong names so finished extractions stay valid.
JUKEBOX = [
    # (number, id, title, origin from BattleTracks_text, bank)
    (1, 'dmc1_public_enemy', 'Public Enemy', 'Devil May Cry / Dante combat music 1', 'bgm_dlc_set_01'),
    (2, 'dmc1_ultra_violet', 'Ultra Violet', 'Devil May Cry / Nelo Angelo fight', 'bgm_dlc_set_01'),
    (3, 'dmc1_lock_and_load', 'Lock & Load', 'Devil May Cry / Dante combat music 2', 'bgm_dlc_set_01'),
    (4, 'dmc2_fire_away', 'Fire Away', 'Devil May Cry 2 / Dante combat music 1', 'bgm_dlc_set_02'),
    (5, 'dmc2_wings_of_the_guardian', 'Wings of the Guardian', 'Devil May Cry 2 / Lucia combat music', 'bgm_dlc_set_02'),
    (6, 'dmc2_shoot_the_works', 'Shoot the Works', 'Devil May Cry 2 / Dante combat music 2', 'bgm_dlc_set_02'),
    (7, 'dmc3_battle_1', 'Battle-1', 'Devil May Cry 3 / Dante combat music', 'bgm_dlc_set_03'),
    (8, 'dmc3_vergil_battle_2', 'Vergil Battle-2', 'Devil May Cry 3 / Vergil fight 2', 'bgm_dlc_set_03'),
    (9, 'dmc3_devils_never_cry', 'Devils Never Cry', 'Devil May Cry 3 / credits', 'bgm_dlc_set_03'),
    (10, 'dmc4_the_time_has_come', 'The Time Has Come', 'Devil May Cry 4 / Nero combat music', 'bgm_dlc_set_04'),
    (11, 'dmc4_lock_and_load_blackened', 'Lock and Load -Blackened Angel mix-', 'Devil May Cry 4 / Dante combat music',
     'bgm_dlc_set_04'),
    (12, 'dmc4_sworn_through_swords', 'Sworn Through Swords', 'Devil May Cry 4 / Berial fight', 'bgm_dlc_set_04'),
    (13, 'vergil', 'Vergil Battle-1', 'Devil May Cry 3 SE / Vergil combat music', 'bgm_dlc_set_05_bst'),
    (14, 'dmc3se_vergil_battle_1', 'Beowulf Battle', 'Devil May Cry 3 / Beowulf fight', 'bgm_dlc_set_05_bst'),
    (15, 'dmc3_beowulf_battle', "Let's Just See", "Devil May Cry 4 SE / Vergil's arrival to Fortuna",
     'bgm_dlc_set_05_bst'),
    (16, 'dmc4se_lets_just_see', 'Devils Never Cry HR/HM Ver.', 'Devil May Cry 5 SE / HR/HM album version',
     'bgm_dlc_set_05_bst'),
]
for _n, _id, _t, _w, _b in JUKEBOX:
    THEMES[_id] = dict(title=_t, who=_w, bank=_b, event='play_jukebox_%02d_battle' % _n, riser=None, jukebox=_n,
                       conf='~85% (list order within the pack; pack = source game: ~95%)')
for _id in ('vergil', 'dmc3se_vergil_battle_1', 'dmc3_beowulf_battle', 'dmc4se_lets_just_see'):
    THEMES[_id]['conf'] = 'certain (matched against the official soundtrack)'
ALIASES = {'bury_the_light': 'vm', 'devil_trigger': 'nero', 'subhuman': 'dante',
           'crimson_cloud': 'v'}
MB_PER_STEM_SECOND = 0.18   # FLAC of decoded 48 kHz stereo Vorbis, measured on the first extractions
RANKS = ['SR_E', 'SR_D', 'SR_C', 'SR_B', 'SR_A', 'SR_S', 'SR_SS', 'SR_SSS']   # index = DMC5 rank (0 = E / none)
BATTLE_STATES = ['off', 'on', 'on_fc', 'off_outro', 'on_stage', 'on_cutscene', 'silence']
ENTRY_CUE, EXIT_CUE = 43573010, 1539036744
RENDERER = 2                # written into the manifest. 1 (no key) let a later clip overwrite an earlier one
OVERLAP_MS = 1.0            # shorter overlaps are rounding between abutting clips
LENGTH_TOLERANCE_MS = 5.0   # decoded WEM vs the clip's src_duration_ms (DMC5's music matches within 1 ms)
MANIFEST_TMP = 'manifest.json.tmp'
ABSENT_TEXT = {'no_bank': 'not found in this DMC5 install',
               'unreadable': 'its sound bank could not be read',
               'no_event': "not in this DMC5 install's sound bank: DMC5's latest update file "
                           '(re_chunk_000.pak.patch_005.pak) is missing, or a DMC5 music mod replaced the bank'}

BELOW_NORMAL = stemcheck.BELOW_NORMAL
low_priority = stemcheck.low_priority


def fnv1(name):
    h = 2166136261
    for c in name.lower().encode('ascii'):
        h = ((h * 16777619) & 0xFFFFFFFF) ^ c
    return h


# ------------------------------------------------------------------------------------------------ RE Engine pak

def murmur3(data, seed=0xFFFFFFFF):
    c1, c2 = 0xCC9E2D51, 0x1B873593
    h = seed
    n = len(data) // 4
    for i in range(n):
        k = struct.unpack_from('<I', data, i * 4)[0]
        k = (k * c1) & 0xFFFFFFFF
        k = ((k << 15) | (k >> 17)) & 0xFFFFFFFF
        k = (k * c2) & 0xFFFFFFFF
        h ^= k
        h = ((h << 13) | (h >> 19)) & 0xFFFFFFFF
        h = (h * 5 + 0xE6546B64) & 0xFFFFFFFF
    tail = data[n * 4:]
    k = 0
    if len(tail) >= 3:
        k ^= tail[2] << 16
    if len(tail) >= 2:
        k ^= tail[1] << 8
    if len(tail) >= 1:
        k ^= tail[0]
        k = (k * c1) & 0xFFFFFFFF
        k = ((k << 15) | (k >> 17)) & 0xFFFFFFFF
        k = (k * c2) & 0xFFFFFFFF
        h ^= k
    h ^= len(data)
    h ^= h >> 16
    h = (h * 0x85EBCA6B) & 0xFFFFFFFF
    h ^= h >> 13
    h = (h * 0xC2B2AE35) & 0xFFFFFFFF
    h ^= h >> 16
    return h


def path_key(path):
    return (murmur3(path.lower().encode('utf-16le')), murmur3(path.upper().encode('utf-16le')))


def zstd_decompress(raw, size):
    try:
        from compression import zstd  # Python 3.14+
        return zstd.decompress(raw)
    except ImportError:
        import zstandard
        return zstandard.ZstdDecompressor().decompress(raw, max_output_size=size)


class PakSet:
    """KPKA v4 reader: re_chunk_000.pak, its patches, then DLC paks (later ones override earlier). A pak that cannot be
    read is skipped and noted in `warnings`."""

    def __init__(self, root):
        files = [os.path.join(root, 're_chunk_000.pak')]
        files += sorted(glob.glob(os.path.join(root, 're_chunk_000.pak.patch_*.pak')))
        files += sorted(glob.glob(os.path.join(root, '*', 're_dlc_000.pak')))
        self.index = {}
        self.files_read = []          # paks that were actually read, relative to root, in load order
        self.warnings = []
        for fn in files:
            try:
                if not os.path.isfile(fn) or os.path.getsize(fn) < 1000:
                    continue
                entries = self._table(fn)
            except (OSError, RuntimeError, struct.error) as e:
                self.warnings.append('skipped %s: %s' % (os.path.relpath(fn, root), e))
                continue
            self.files_read.append(os.path.relpath(fn, root))
            self.index.update(entries)
        if not self.index:
            raise RuntimeError('no DMC5 paks could be read in %s%s' % (root, ''.join('\n  ' + w for w in self.warnings)))

    @staticmethod
    def _table(fn):
        size = os.path.getsize(fn)
        with open(fn, 'rb') as f:
            magic, major, minor, flags, count, _ = struct.unpack('<4sBBHII', f.read(16))
            if magic != b'KPKA':
                raise RuntimeError('not a pak file')
            if flags:
                raise RuntimeError('pak feature flags 0x%x (not a DMC5 pak?)' % flags)
            if 16 + 48 * count > size:
                raise RuntimeError('the file table is cut off')
            tbl = f.read(48 * count)
        out = {}
        for i in range(count):
            hl, hu, off, cs, ds, attr, _ = struct.unpack_from('<IIQQQQQ', tbl, i * 48)
            out[(hl, hu)] = (fn, off, cs, ds, attr)
        return out

    def has(self, path):
        return path_key(path) in self.index

    def read(self, path):
        fn, off, cs, ds, attr = self.index[path_key(path)]
        with open(fn, 'rb') as f:
            f.seek(off)
            raw = f.read(cs)
        if len(raw) != cs:
            raise RuntimeError('%s: %s is cut off' % (path, os.path.basename(fn)))
        c = attr & 0xF
        if c == 0:
            return raw
        if c == 1:
            return zlib.decompress(raw, -15)
        if c == 2:
            return zstd_decompress(raw, ds)
        raise RuntimeError('%s: unknown compression %d' % (path, c))


def akpk_streams(data):
    """Wwise file package (AKPK, v1, 32-bit ids): {wem id: (offset, size)}."""
    magic, hsize, ver, lang_sz, bank_sz, stream_sz, ext_sz = struct.unpack_from('<4sIIIIII', data, 0)
    if magic != b'AKPK':
        raise RuntimeError('not an AKPK package')
    p = 28 + lang_sz + bank_sz
    n = struct.unpack_from('<I', data, p)[0]
    out = {}
    for i in range(n):
        wid, block, size, off, lang = struct.unpack_from('<IIIII', data, p + 4 + 20 * i)
        out[wid] = (off * block, size)
    return out


def bank_media(data):
    """In-bank media (DIDX + DATA): {wem id: bytes}."""
    p, ch = 0, {}
    while p + 8 <= len(data):
        tag, sz = data[p:p + 4], struct.unpack_from('<I', data, p + 4)[0]
        ch[tag] = (p + 8, sz)
        p += 8 + sz
    out = {}
    if b'DIDX' in ch and b'DATA' in ch:
        o, sz = ch[b'DIDX']
        d0 = ch[b'DATA'][0]
        for i in range(sz // 12):
            wid, off, size = struct.unpack_from('<III', data, o + 12 * i)
            out[wid] = data[d0 + off:d0 + off + size]
    return out


# ------------------------------------------------------------------------------------------------ wwiser XML -> model

def _fields(o):
    return o.findall('field')


def fval(o, name, default=None, conv=None):
    for f in o.iter('field'):
        if f.get('name') == name:
            v = f.get('value')
            return conv(v) if conv else v
    return default


def fval_here(o, name, default=None, conv=None):
    for f in _fields(o):
        if f.get('name') == name:
            v = f.get('value')
            return conv(v) if conv else v
    return default


def ffmt_here(o, name):
    for f in _fields(o):
        if f.get('name') == name:
            fmt = f.get('valuefmt') or f.get('value')
            return fmt.split('[')[-1].rstrip(']') if '[' in fmt else fmt
    return None


def child(o, name):
    for c in o.iter('object'):
        if c.get('name') == name:
            return c
    return None


def lst(o, name):
    for c in o.iter('list'):
        if c.get('name') == name:
            return c
    return None


def props(o):
    """First NodeInitialParams property bundle: {'Volume': -3.0, 'Loop': 0, ...}."""
    out = {}
    nip = child(o, 'NodeInitialParams')
    if nip is None:
        return out
    for pb in nip.findall('object'):
        if pb.get('name', '').startswith('AkPropBundle<AkPropValue'):
            for p in pb.iter('object'):
                if p.get('name') == 'AkPropBundle':
                    out[ffmt_here(p, 'pID')] = float(fval_here(p, 'pValue'))
    return out


def graph(o):
    return [[float(fval_here(p, 'From')), float(fval_here(p, 'To')), ffmt_here(p, 'Interp')]
            for p in o.iter('object') if p.get('name') == 'AkRTPCGraphPoint']


def lin_db_to_gain(v):
    """v125 curve scaling 'dB' (ScalingFromLin_dB): the stored value v in [-1, 1] means gain (v + 1); -1 = mute."""
    return max(0.0, min(2.0, v + 1.0))


def rtpcs(o):
    out = []
    ir = child(o, 'InitialRTPC')
    if ir is None:
        return out
    for r in ir.iter('object'):
        if r.get('name') == 'RTPC':
            scaling = ffmt_here(r, 'eScaling')
            pts = graph(r)
            if scaling == 'dB':
                pts = [[x, round(lin_db_to_gain(y), 5), i] for x, y, i in pts]
            out.append(dict(rtpc_id=int(fval_here(r, 'RTPCID')), param=ffmt_here(r, 'ParamID'),
                            scaling=scaling, accum=ffmt_here(r, 'rtpcAccum'), curve_gain=pts))
    return out


def state_chunks(o, objs):
    """State-driven property changes: [{group, state, props}]. v125 keeps the values in separate CAkState objects
    (ulStateInstanceID); e.g. the riser playlists carry Volume -96 for sr_none / off / on / off_outro / silence."""
    out = []
    sc = child(o, 'StateChunk')
    if sc is None:
        return out
    for g in sc.iter('object'):
        if g.get('name') == 'AkStateGroupChunk':
            gid = int(fval_here(g, 'ulStateGroupID'))
            for st in g.iter('object'):
                if st.get('name') == 'AkState':
                    sid = int(fval_here(st, 'ulStateID'))
                    inst = fval_here(st, 'ulStateInstanceID', conv=int)
                    pp = {}
                    so = objs.get(inst)
                    if so is not None:
                        for p in so.iter('object'):
                            if p.get('name') == 'AkPropBundle':
                                name = ffmt_here(p, 'pID')
                                if name in ('Volume', 'LPF', 'HPF', 'MakeUpGain', 'Pitch'):
                                    pp[name] = float(fval_here(p, 'pValue'))
                    out.append(dict(group=gid, state=sid, props=pp))
    return out


def meter(o):
    mi = child(o, 'AkMeterInfo')
    if mi is None:
        return None
    flag = None
    parent = o
    for f in parent.iter('field'):
        if f.get('name') == 'bMeterInfoFlag':
            flag = int(f.get('value'))
            break
    m = dict(tempo=float(fval_here(mi, 'fTempo')), beats_per_bar=int(fval_here(mi, 'uTimeSigNumBeatsBar')),
             beat_value=int(fval_here(mi, 'uTimeSigBeatValue')), grid_ms=float(fval_here(mi, 'fGridPeriod')),
             grid_offset_ms=float(fval_here(mi, 'fGridOffset')))
    return m if flag else None   # flag 0 = inherit the parent's meter


def fade(o):
    if o is None:
        return None
    return dict(time_ms=int(fval_here(o, 'transitionTime')), curve=ffmt_here(o, 'eFadeCurve'),
                offset_ms=int(fval_here(o, 'iFadeOffset')))


def rules(o):
    out = []
    rl = lst(o, 'pRules')
    if rl is None:
        return out
    for r in rl.findall('object'):
        src = [int(f.get('value')) for f in _fields(r) if f.get('name') == 'srcID']
        dst = [int(f.get('value')) for f in _fields(r) if f.get('name') == 'dstID']
        s, d = child(r, 'AkMusicTransSrcRule'), child(r, 'AkMusicTransDstRule')
        rule = dict(src=src, dst=dst,
                    src_sync=ffmt_here(s, 'eSyncType'), src_cue_filter=int(fval_here(s, 'uCueFilterHash')),
                    fade_out=fade(s), play_post_exit=int(fval_here(s, 'bPlayPostExit')) != 0,
                    fade_in=fade(d), dst_entry=ffmt_here(d, 'eEntryType'),
                    dst_cue_filter=int(fval_here(d, 'uCueFilterHash')),
                    jump_to_item=int(fval_here(d, 'uJumpToID')) or None,
                    play_pre_entry=int(fval_here(d, 'bPlayPreEntry')) != 0,
                    dst_match_src_cue=int(fval_here(d, 'bDestMatchSourceCueName')) != 0,
                    transition_segment=None)
        t = child(r, 'AkMusicTransitionObject')
        if t is not None:
            rule['transition_segment'] = dict(
                segment=int(fval_here(t, 'segmentID')), fade_in=fade(child(t, 'fadeInParams')),
                fade_out=fade(child(t, 'fadeOutParams')),
                play_pre_entry=int(fval_here(t, 'bPlayPreEntry')) != 0,
                play_post_exit=int(fval_here(t, 'bPlayPostExit')) != 0)
        out.append(rule)
    return out


def children_ids(o):
    ch = child(o, 'Children')
    if ch is None:
        return []
    return [int(f.get('value')) for f in _fields(ch) if f.get('name') == 'ulChildID']


class Bank:
    def __init__(self, xml_path):
        root = ET.parse(xml_path).getroot()
        self.objs = {}
        for o in root.iter('object'):
            n = o.get('name', '')
            if n.startswith('CAk'):
                i = fval_here(o, 'ulID', conv=int)
                if i is None and n == 'CAkState':
                    i = fval_here(o, 'ulStateID', conv=int)   # state values are keyed by their instance id
                if i is not None:
                    self.objs[i] = o
        self.nodes = {}  # id -> model dict for every music node reached

    def kind(self, i):
        return self.objs[i].get('name') if i in self.objs else None

    def events(self):
        """Ids of every CAkEvent in the bank (BinBank in wwise_bnk.py has the same helper)."""
        return {i for i, o in self.objs.items() if o.get('name') == 'CAkEvent'}

    def event_target(self, event_id):
        ev = self.objs.get(event_id)
        if ev is None or ev.get('name') != 'CAkEvent':
            raise KeyError('event %d not in bank' % event_id)
        for f in ev.iter('field'):
            if f.get('name') == 'ulActionID':
                act = self.objs[int(f.get('value'))]
                tgt = fval(act, 'idExt', conv=int)
                if tgt in self.objs:
                    return tgt
        raise KeyError('event %d plays nothing in this bank' % event_id)

    # every node: type, props, meter (own, or None = inherit), rules, children
    def walk(self, i, parent_meter=None):
        if i in self.nodes or i not in self.objs:
            return
        o = self.objs[i]
        t = o.get('name')
        own = meter(o) if t in ('CAkMusicSwitchCntr', 'CAkMusicRanSeqCntr', 'CAkMusicSegment') else None
        m = own or parent_meter
        n = dict(id=i, props=props(o), rtpc=rtpcs(o), states=state_chunks(o, self.objs))
        if t == 'CAkMusicSwitchCntr':
            n.update(type='switch', meter=m, rules=rules(o), children=children_ids(o),
                     continue_playback=fval(o, 'bIsContinuePlayback', conv=int) == 1,
                     args=[int(f.get('value')) for f in o.iter('field') if f.get('name') == 'ulGroup'],
                     tree=self.decision_tree(o))
        elif t == 'CAkMusicRanSeqCntr':
            pl = lst(o, 'pPlayList')
            n.update(type='playlist', meter=m, rules=rules(o), children=children_ids(o),
                     items=[self.pl_item(x) for x in pl.findall('object')] if pl is not None else [])
        elif t == 'CAkMusicSegment':
            markers = []
            for mk in o.iter('object'):
                if mk.get('name') == 'AkMusicMarkerWwise':
                    markers.append(dict(id=int(fval_here(mk, 'id')), pos_ms=float(fval_here(mk, 'fPosition')),
                                        name=fval_here(mk, 'pMarkerName')))
            n.update(type='segment', meter=m, duration_ms=float(fval(o, 'fDuration')), markers=markers,
                     children=children_ids(o))
        elif t == 'CAkMusicTrack':
            clips = []
            for s in o.iter('object'):
                if s.get('name') == 'AkTrackSrcInfo':
                    clips.append(dict(subtrack=int(fval_here(s, 'trackID')), source=int(fval_here(s, 'sourceID')),
                                      play_at_ms=float(fval_here(s, 'fPlayAt')),
                                      begin_trim_ms=float(fval_here(s, 'fBeginTrimOffset')),
                                      end_trim_ms=float(fval_here(s, 'fEndTrimOffset')),
                                      src_duration_ms=float(fval_here(s, 'fSrcDuration'))))
            sources = {}
            for s in o.iter('object'):
                if s.get('name') == 'AkBankSourceData':
                    sources[fval(s, 'sourceID', conv=int)] = ffmt_here(s, 'StreamType')
            autos = []
            for a in o.iter('object'):
                if a.get('name') == 'AkClipAutomation':
                    autos.append(dict(clip=int(fval_here(a, 'uClipIndex')), type=ffmt_here(a, 'eAutoType'),
                                      points=graph(a)))
            track_type = next((f.get('valuefmt').split('[')[-1].rstrip(']') for f in o.iter('field')
                               if f.get('name') == 'eTrackType'), 'Normal')
            n.update(type='track', track_type=track_type,
                     subtracks=fval(o, 'numSubTrack', conv=int), clips=clips, sources=sources, automation=autos,
                     children=[])
        else:
            n.update(type=t, children=[])
        self.nodes[i] = n
        for c in n['children']:
            self.walk(c, m)
        for r in n.get('rules', []):
            ts = r['transition_segment']
            if ts:
                self.walk(ts['segment'], m)

    def pl_item(self, it):
        d = dict(item_id=int(fval_here(it, 'playlistItemID')), segment=int(fval_here(it, 'SegmentID')) or None,
                 mode=ffmt_here(it, 'eRSType'), loop=int(fval_here(it, 'Loop')),
                 weight=int(fval_here(it, 'Weight')), avoid_repeat=int(fval_here(it, 'wAvoidRepeatCount')),
                 shuffle=int(fval_here(it, 'bIsShuffle')) != 0, children=[])
        sub = None
        for l2 in it.findall('list'):
            sub = l2
        if sub is not None:
            d['children'] = [self.pl_item(x) for x in sub.findall('object')]
        if d['segment']:
            del d['children']
            d['mode'] = None
        return d

    def decision_tree(self, o):
        """Flatten the switch's decision tree: [{'path': [state ids per argument, 0 = any], 'node': id}]."""
        dt = child(o, 'AkDecisionTree')
        out = []

        def rec(node, path):
            key = int(fval_here(node, 'key'))
            an = fval_here(node, 'audioNodeId')
            p = path + [key]
            if an is not None:
                out.append(dict(path=p[1:], node=int(an)))
            for l2 in node.findall('list'):
                for c in l2.findall('object'):
                    rec(c, p)
        for l2 in dt.findall('list'):
            for c in l2.findall('object'):
                rec(c, [])
        return out


# ------------------------------------------------------------------------------------------------ audio

def run_quiet(cmd, cwd):
    flags = BELOW_NORMAL if os.name == 'nt' else 0
    r = subprocess.run(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, creationflags=flags)
    if r.returncode != 0:
        raise RuntimeError('%s failed: %s' % (os.path.basename(cmd[0]), r.stdout.decode(errors='replace')[-500:]))


class Decoder:
    def __init__(self, vgmstream, work, pck, pck_index, media):
        self.vgm, self.work, self.pck, self.pidx, self.media = vgmstream, work, pck, pck_index, media
        self.cache = {}

    def get(self, wem_id, expected_ms=None):
        """-> (rate, channels, array('h') interleaved). `expected_ms` = the clip's src_duration_ms: the decoded length
        must match it (vgmstream returns 0 even when its write fails or the WEM is cut)."""
        if wem_id not in self.cache:
            self.cache = {wem_id: self._decode(wem_id)}   # keep one: the same source is used by neighbouring tracks
        rate, ch, a = self.cache[wem_id]
        if expected_ms is not None:
            got_ms = len(a) // ch * 1000.0 / rate
            if abs(got_ms - expected_ms) > LENGTH_TOLERANCE_MS:
                raise RuntimeError(self._damaged(wem_id, '%.3f s decoded, DMC5 says %.3f s' %
                                                 (got_ms / 1000.0, expected_ms / 1000.0)))
        return self.cache[wem_id]

    def _damaged(self, wem_id, why):
        return ('audio %d did not decode completely (%s). The disk may be full (temporary folder %s), or DMC5\'s '
                'files are damaged (in Steam: Verify integrity of game files).' % (wem_id, why, self.work))

    def _decode(self, wem_id):
        if wem_id in self.pidx:
            off, size = self.pidx[wem_id]
            data = self.pck[off:off + size]
            if len(data) != size:
                raise RuntimeError(self._damaged(wem_id, 'the sound package is cut off'))
        elif wem_id in self.media:
            data = self.media[wem_id]
        else:
            raise KeyError('WEM %d is in neither the package nor the bank' % wem_id)
        src = os.path.join(self.work, '%d.wem' % wem_id)
        dst = os.path.join(self.work, '%d.wav' % wem_id)
        try:
            with open(src, 'wb') as f:
                f.write(data)
            try:
                run_quiet([self.vgm, '-o', dst, src], self.work)
                with wave.open(dst, 'rb') as w:
                    rate, ch, sw = w.getframerate(), w.getnchannels(), w.getsampwidth()
                    if sw != 2:
                        raise RuntimeError('WEM %d: %d-byte samples' % (wem_id, sw))
                    n = w.getnframes()
                    raw = w.readframes(n)
            except (OSError, EOFError, wave.Error) as e:
                raise RuntimeError(self._damaged(wem_id, '%s: %s' % (type(e).__name__, e)))
            except RuntimeError as e:
                raise RuntimeError(self._damaged(wem_id, str(e)))
            if len(raw) != n * ch * 2:
                raise RuntimeError(self._damaged(wem_id, 'the WAV is shorter than its header says'))
            a = array.array('h')
            a.frombytes(raw)
        finally:
            for p in (src, dst):
                if os.path.isfile(p):
                    os.remove(p)
        return rate, ch, a


def interp_points(points, x):
    if x <= points[0][0]:
        return points[0][1]
    for (x0, y0, mode), (x1, y1, _) in zip(points, points[1:]):
        if x <= x1:
            if mode == 'Constant' or x1 == x0:
                return y0
            return y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    return points[-1][1]


def mix_clip(out, buf, t0, t1, ch, written):
    """Add one rendered clip (`buf` = frames t0..t1) into the stem. Frames no earlier clip wrote are copied; frames
    where clips overlap are summed with int16 saturation."""
    if t1 <= t0:
        return
    pos = t0
    for x, y in sorted((max(t0, x), min(t1, y)) for x, y in written if x < t1 and y > t0):
        if x > pos:
            out[pos * ch:x * ch] = buf[(pos - t0) * ch:(x - t0) * ch]
            pos = x
        if y > pos:
            lo, hi, off = pos * ch, y * ch, t0 * ch
            out[lo:hi] = array.array('h', [32767 if v > 32767 else -32768 if v < -32768 else v
                                           for v in map(operator.add, out[lo:hi], buf[lo - off:hi - off])])
            pos = y
    if pos < t1:
        out[pos * ch:t1 * ch] = buf[(pos - t0) * ch:]
    written.append((t0, t1))


def render_track(dec, track, seg_ms, notes):
    """Render a track's clips on the segment timeline -> (rate, ch, array('h')) or None (no clips). Each clip is
    rendered and faded in its own buffer, then added to the stem (DMC5 overlaps clips to crossfade them)."""
    clips = [c for c in track['clips'] if c['subtrack'] == 0]
    if len(set(c['subtrack'] for c in track['clips'])) > 1:
        notes.append('track %d has %d subtracks (%s): rendered subtrack 0 only' %
                     (track['id'], track['subtracks'], track['track_type']))
    if not clips:
        return None
    rate, ch, _ = dec.get(clips[0]['source'], clips[0]['src_duration_ms'])
    n_out = int(round(seg_ms * rate / 1000.0))
    out = array.array('h', bytes(2 * ch * n_out))
    written = []                        # frame spans of the clips already in `out`
    loops = track['props'].get('Loop') is not None
    for ci, c in enumerate(track['clips']):
        if c['subtrack'] != 0:
            continue
        r2, ch2, src = dec.get(c['source'], c['src_duration_ms'])
        if (r2, ch2) != (rate, ch):
            raise RuntimeError('track %d mixes formats' % track['id'])
        src_frames = len(src) // ch
        f_at = c['play_at_ms'] * rate / 1000.0
        t0 = int(round((c['play_at_ms'] + c['begin_trim_ms']) * rate / 1000.0))
        t1 = int(round((c['play_at_ms'] + c['src_duration_ms'] + c['end_trim_ms']) * rate / 1000.0))
        t0, t1 = max(0, t0), min(n_out, t1)
        if t1 > t0 + src_frames and not loops:
            notes.append('track %d clip %d is longer than its source without a Loop property: looped anyway'
                         % (track['id'], ci))
        buf = array.array('h', bytes(2 * ch * max(0, t1 - t0)))   # this clip alone: frames t0..t1
        t = t0
        while t < t1:                       # copy in runs, wrapping around the source (looping clips)
            sp = int(round(t - f_at)) % src_frames
            run = min(t1 - t, src_frames - sp)
            buf[(t - t0) * ch:(t - t0 + run) * ch] = src[sp * ch:(sp + run) * ch]
            t += run
        clip_start_s = t0 / rate
        for a in track['automation']:
            if a['clip'] != ci:
                continue
            if a['type'] in ('FadeIn', 'FadeOut'):
                pts = a['points']
                lo = int(round((clip_start_s + pts[0][0]) * rate))
                hi = int(round((clip_start_s + pts[-1][0]) * rate))
                for fr in range(max(lo, t0), min(hi, t1)):
                    g = interp_points(pts, fr / rate - clip_start_s)
                    if g < 0.9999:
                        base = (fr - t0) * ch
                        for k in range(ch):
                            buf[base + k] = int(buf[base + k] * g)
                # outside the fade's points: before a fade-in is silent, after a fade-out is silent
                if a['type'] == 'FadeIn' and pts[0][1] <= 0.0:
                    end = min(max(lo, t0), t1)
                    if end > t0:
                        buf[:(end - t0) * ch] = array.array('h', bytes(2 * ch * (end - t0)))
                if a['type'] == 'FadeOut' and pts[-1][1] <= 0.0 and hi < t1:
                    start = max(hi, t0)
                    buf[(start - t0) * ch:] = array.array('h', bytes(2 * ch * (t1 - start)))
            else:
                notes.append('track %d clip %d: %s automation not baked (%d points)' %
                             (track['id'], ci, a['type'], len(a['points'])))
        mix_clip(out, buf, t0, t1, ch, written)
    return rate, ch, out


def clips_overlap(clips, seg_ms):
    """True if two audible clips of a stem share more than OVERLAP_MS of the segment timeline (renderer 1 cut the
    earlier one off there instead of mixing the two)."""
    spans = sorted((max(0.0, c['play_at_ms'] + c['begin_trim_ms']),
                    min(seg_ms, c['play_at_ms'] + c['src_duration_ms'] + c['end_trim_ms']))
                   for c in clips if c['subtrack'] == 0)
    end = None
    for a, b in spans:
        if b <= a:
            continue
        if end is not None and min(end, b) - a > OVERLAP_MS:
            return True
        end = b if end is None else max(end, b)
    return False


def write_audio(path_noext, rate, ch, data, a, work):
    """Rendered PCM -> WAV in the work folder -> dhw_oggenc (a.format 'ogg' | 'flac') -> length check -> WAV deleted.
    Returns (file name, [mean_db, peak_db]). DMC5's 4-channel music is quad (FL FR RL RR); dhw_oggenc keeps that order."""
    fmt = a.format
    wav = os.path.join(work, 'stem.wav')
    out = path_noext + '.' + fmt
    with wave.open(wav, 'wb') as w:
        w.setnchannels(ch)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(data.tobytes())
    try:
        st = stemcheck.encode(a.oggenc, wav, out, fmt, a.quality)
        frames = len(data) // ch
        if st['frames'] != frames or st['channels'] != ch:
            raise stemcheck.StemError('encoder read %s frames / %s channels, expected %d / %d' %
                                      (st['frames'], st['channels'], frames, ch))
        stemcheck.check_stem(out, fmt, frames)
    except Exception:
        if os.path.isfile(out):
            os.remove(out)
        raise
    finally:
        if os.path.isfile(wav):
            os.remove(wav)
    return os.path.basename(out), [st['mean_db'], st['peak_db']]


# ------------------------------------------------------------------------------------------------ theme model

def state_name_map():
    names = BATTLE_STATES + [r.lower() for r in RANKS] + ['sr_none']
    return {fnv1(n): n for n in names}


def summarize_switch(bank, sw_id, kind):
    """Map the switch's decision tree to {'pre_combat', 'combat': {rank: node}, 'outro', ...}."""
    sw = bank.nodes[sw_id]
    names = state_name_map()
    args = sw['args']
    a_battle = args.index(fnv1('bgm_battle')) if fnv1('bgm_battle') in args else None
    a_rank = args.index(fnv1('BGM_SRANK')) if fnv1('BGM_SRANK') in args else None
    a_riser = args.index(fnv1('BGM_RISER_CONTROL')) if fnv1('BGM_RISER_CONTROL') in args else None
    others = [k for k in range(len(args)) if k not in (a_battle, a_rank, a_riser)]
    res = dict(by_state={}, combat_by_rank={}, riser_on_by_rank={})
    for e in sw['tree']:
        p = e['path']
        if any(p[k] != 0 for k in others):
            continue                         # mission / secret-mission specific branches: not used in Wilds
        if kind == 'battle':
            b = names.get(p[a_battle], str(p[a_battle]))
            r = names.get(p[a_rank], 0) if a_rank is not None else 0
            if b == 'on_fc':
                if r == 0:
                    for rk in RANKS:
                        res['combat_by_rank'].setdefault(rk, e['node'])
                else:
                    res['combat_by_rank'][r.upper()] = e['node']
            else:
                res['by_state'][b] = e['node']
        else:
            ctl = names.get(p[a_riser], str(p[a_riser]))
            r = names.get(p[a_rank], 0)
            if ctl == 'on' and r:
                res['riser_on_by_rank'][r.upper()] = e['node']
            else:
                res['by_state']['riser_' + ctl] = e['node']
    return res


def is_silent(bank, nid, seen=None):
    """True if the node plays no audio (DMC5 uses 1-s empty segments as 'silence')."""
    seen = seen or set()
    if nid in seen or nid not in bank.nodes:
        return True
    seen.add(nid)
    n = bank.nodes[nid]
    if n['type'] == 'track':
        return not n['clips']
    return all(is_silent(bank, c, seen) for c in n['children'])


def phase_nodes(bank, sw_id, info):
    """Boss-phase switch (one argument: the state group info['phase_group']): {phase: node id} by looking each state
    name up (FNV-1 of the lower-case name) in the switch's decision tree."""
    sw = bank.nodes[sw_id]
    gid = fnv1(info['phase_group'])
    if sw['args'] != [gid]:
        raise KeyError('switch %d is not a single-argument %s switch (args %s)' % (sw_id, info['phase_group'],
                                                                                   sw['args']))
    by_state = {e['path'][0]: e['node'] for e in sw['tree'] if len(e['path']) == 1}
    out = {}
    for phase, names in info['phase_states'].items():
        for nm in names:
            if fnv1(nm) in by_state:
                out[phase] = by_state[fnv1(nm)]
                break
        else:
            raise KeyError('no state %s for phase %s in switch %d' % ('/'.join(names), phase, sw_id))
    return out


def build_phase_manifest(bank, theme, info, sw_id):
    ph = phase_nodes(bank, sw_id, info)
    m = dict(format='dhw-music-1', theme=theme, title=info['title'], character=info['who'],
             source=dict(game='Devil May Cry 5', bank=info['bank'], event=info['event'], event_id=fnv1(info['event']),
                         switch=sw_id, state_group=info['phase_group']),
             rank_names=RANKS, notes=[])
    start, dt, rush = ph['start'], ph['dt'], ph['rush']
    by_rank = {'SR_E': start, 'SR_D': start, 'SR_C': start, 'SR_B': start, 'SR_A': start, 'SR_S': dt,
               'SR_SS': rush, 'SR_SSS': rush}
    m['states'] = dict(pre_combat=start, outro=ph['end'], off=ph['silence'], silence=ph['silence'],
                       combat_by_rank=by_rank)
    m['phase_driven'] = True
    m['phases'] = dict(start=start, dt=dt, rush=rush)
    m['switch'] = dict(meter=bank.nodes[sw_id]['meter'], props=bank.nodes[sw_id]['props'],
                       continue_playback=bank.nodes[sw_id]['continue_playback'], rules=bank.nodes[sw_id]['rules'])
    used = set(v for v in m['states'].values() if isinstance(v, int)) | set(by_rank.values())
    for r in m['switch']['rules']:
        if r['transition_segment']:
            used.add(r['transition_segment']['segment'])
    m['nodes'] = {}
    for nid in sorted(used):
        add_node(bank, nid, m['nodes'])
    m['type'] = 'dynamic'
    m['title_confidence'] = info.get('conf')
    return m


def build_manifest(bank, theme, info, sw_id, riser_id):
    if info.get('phase_group'):
        return build_phase_manifest(bank, theme, info, sw_id)
    m = dict(format='dhw-music-1', theme=theme, title=info['title'], character=info['who'],
             source=dict(game='Devil May Cry 5', bank=info['bank'], event=info['event'], event_id=fnv1(info['event']),
                         switch=sw_id, riser_event=info['riser'], riser_switch=riser_id),
             rank_names=RANKS,
             rtpc=dict(name='BGM_SRANK_PARAM', id=fnv1('BGM_SRANK_PARAM'),
                       meaning='rank index (0 = E/none, 1 = D .. 7 = SSS) + gauge fill 0..1 (inferred, see doc)'),
             notes=[])
    st = summarize_switch(bank, sw_id, 'battle')
    m['states'] = dict(pre_combat=st['by_state'].get('on'), outro=st['by_state'].get('off_outro'),
                       off=st['by_state'].get('off'), silence=st['by_state'].get('silence'),
                       combat_by_rank=st['combat_by_rank'])
    m['switch'] = dict(meter=bank.nodes[sw_id]['meter'], props=bank.nodes[sw_id]['props'],
                       continue_playback=bank.nodes[sw_id]['continue_playback'], rules=bank.nodes[sw_id]['rules'])
    if riser_id:
        rs = summarize_switch(bank, riser_id, 'riser')
        m['riser'] = dict(on_by_rank=rs['riser_on_by_rank'], off=rs['by_state'].get('riser_off'),
                          meter=bank.nodes[riser_id]['meter'], props=bank.nodes[riser_id]['props'],
                          rules=bank.nodes[riser_id]['rules'],
                          control='BGM_RISER_CONTROL on/off (DMC5 WwiseStylishRankStateManager.Riser)')
    # which nodes the player needs
    used = set(v for v in m['states'].values() if isinstance(v, int))
    used |= set(m['states']['combat_by_rank'].values())
    if riser_id:
        used |= set(m['riser']['on_by_rank'].values())
        if m['riser']['off']:
            used.add(m['riser']['off'])
    for r in m['switch']['rules'] + (m['riser']['rules'] if riser_id else []):
        if r['transition_segment']:
            used.add(r['transition_segment']['segment'])
    m['nodes'] = {}
    for nid in sorted(used):
        add_node(bank, nid, m['nodes'])
    # dynamic = the combat node depends on the rank (DMC5's 4 character themes); straight = one playlist (intro + loop)
    combat = sorted(set(m['states']['combat_by_rank'].values()))
    m['type'] = 'dynamic' if len(combat) > 1 else 'straight'
    m['title_confidence'] = info.get('conf')
    if info.get('jukebox'):
        m['jukebox'] = info['jukebox']
    if m['type'] == 'straight' and combat:
        pl = m['nodes'].get(str(combat[0]))
        if pl and pl['type'] == 'playlist':
            intro, loop = straight_parts(pl['items'])
            m['straight'] = dict(playlist=combat[0], intro=intro, loop=loop,
                                 note='play intro once, then loop forever (segments chained exit -> entry)')
    return m


def straight_parts(items):
    """Top-level sequence of a straight track: items played once = intro, the infinite one(s) = loop."""
    intro, loop = [], []

    def segs(it):
        if it.get('segment'):
            return [it['segment']]
        out = []
        for c in it.get('children', []):
            out += segs(c)
        return out
    top = items
    if len(items) == 1 and not items[0].get('segment'):
        top = items[0]['children']
    for it in top:
        (loop if it['loop'] == 0 else intro).extend(segs(it))
    return intro, loop


def describe(m):
    """Lengths and size estimate for --list."""
    N = m['nodes']

    def seg_len(s):
        n = N.get(str(s))
        return (n['exit_ms'] - n['entry_ms']) / 1000.0 if n else 0.0
    stem_s = sum(n['duration_ms'] / 1000.0 * len([x for x in n['stems']]) for n in N.values()
                 if n['type'] == 'segment' and not n['silent'])
    d = dict(type=m['type'], stem_seconds=stem_s, est_mb=stem_s * MB_PER_STEM_SECOND)
    if m['type'] == 'straight' and m.get('straight'):
        d['intro_s'] = sum(seg_len(s) for s in m['straight']['intro'])
        d['loop_s'] = sum(seg_len(s) for s in m['straight']['loop'])
        d['structure'] = 'intro %.1f s + loop %.1f s' % (d['intro_s'], d['loop_s'])
    elif m.get('phase_driven'):
        p = m['phases']
        d['structure'] = 'phase: start %s / dt %s / rush %s, outro %s' % (p['start'], p['dt'], p['rush'],
                                                                        m['states']['outro'])
    else:
        st = m['states']['combat_by_rank']
        low, high = st.get('SR_D'), st.get('SR_S')
        d['structure'] = 'rank-driven: low playlist %s (E..A, RTPC layers), high %s (S..SSS)%s' % (
            low, high, ', riser' if m.get('riser') else '')
    mt = m['switch']['meter']
    pl = N.get(str(m['states']['combat_by_rank'].get('SR_D')))
    if pl and pl.get('meter'):
        mt = pl['meter']
    d['tempo'] = mt['tempo'] if mt else None
    return d


def add_node(bank, nid, out):
    if str(nid) in out or nid not in bank.nodes:
        return
    n = bank.nodes[nid]
    silent = is_silent(bank, nid)
    if n['type'] == 'playlist':
        out[str(nid)] = dict(type='playlist', silent=silent, volume_db=n['props'].get('Volume', 0.0),
                             meter=n['meter'], items=n['items'], rules=n['rules'],
                             rtpc=n['rtpc'], state_props=n['states'])
        for c in n['children']:
            add_node(bank, c, out)
    elif n['type'] == 'segment':
        cues = [mk['pos_ms'] for mk in n['markers'] if mk['id'] not in (ENTRY_CUE, EXIT_CUE)]
        entry = next((mk['pos_ms'] for mk in n['markers'] if mk['id'] == ENTRY_CUE), 0.0)
        exit_ = next((mk['pos_ms'] for mk in n['markers'] if mk['id'] == EXIT_CUE), n['duration_ms'])
        out[str(nid)] = dict(type='segment', silent=silent, duration_ms=n['duration_ms'], entry_ms=entry,
                             exit_ms=exit_, cues_ms=sorted(set(cues)), volume_db=n['props'].get('Volume', 0.0),
                             meter=n['meter'], rtpc=n['rtpc'], state_props=n['states'],
                             stems=[dict(track=c) for c in n['children']])
    elif n['type'] == 'switch':
        out[str(nid)] = dict(type='switch', note='nested switch: not handled by the prototype')


def render_all(bank, m, dec, theme_dir, a, work):
    notes = m['notes']
    structure_only = a.structure_only
    loudness = {}
    for nid, node in m['nodes'].items():
        if node['type'] != 'segment':
            continue
        for k, stem in enumerate(node['stems']):
            tr = bank.nodes[stem['track']]
            stem.update(track_type=tr['track_type'], volume_db=tr['props'].get('Volume', 0.0),
                        loop_prop=tr['props'].get('Loop'), rtpc=tr['rtpc'],
                        sources=sorted(set(c['source'] for c in tr['clips'])),
                        clips=tr['clips'], automation=tr['automation'], file=None)
            if not tr['clips'] or structure_only:
                continue
            res = render_track(dec, tr, node['duration_ms'], notes)
            if res is None:
                continue
            rate, ch, data = res
            name, loud = write_audio(os.path.join(theme_dir, 'audio', '%s_%d' % (nid, k)), rate, ch, data, a, work)
            stem['file'] = 'audio/' + name
            loudness[stem['file']] = loud
            stem['rate'], stem['channels'] = rate, ch
            print('  segment %s stem %d -> %s' % (nid, k, stem['file']), flush=True)
    if loudness:
        m['loudness'] = loudness      # the cache normalize_music.py reads: {file: [mean_db, peak_db]}


# ------------------------------------------------------------------------------------------------ main

def is_inside(path, folder):
    p, f = os.path.normcase(os.path.abspath(path)), os.path.normcase(os.path.abspath(folder))
    return p == f or p.startswith(f.rstrip('\\/') + os.sep)


def bnk_path(bank):
    return 'natives/x64/sound/wwise/%s.bnk.2.x64' % bank


def pck_path(bank):
    return 'natives/x64/streaming/sound/wwise/%s.pck.3.x64' % bank


class Session:
    """One run: the paks, a work folder, and each bank read at most once (with our own reader; `a.wwiser` = the dev-only
    XML path). Anything unreadable is skipped and noted in `warnings`."""

    def __init__(self, a, work):
        self.a, self.work = a, work
        self.ps = PakSet(a.dmc5)
        self.banks = {}
        self.bad_banks = {}           # name -> why it could not be read
        self.warnings = list(self.ps.warnings)

    def bank(self, name):
        if name in self.bad_banks:
            raise RuntimeError(self.bad_banks[name])
        if name not in self.banks:
            try:
                self.banks[name] = self._read_bank(name)
            except Exception as e:
                self.bad_banks[name] = 'the sound bank %s could not be read (%s: %s)' % (name, type(e).__name__, e)
                self.warnings.append('skipped: ' + self.bad_banks[name])
                raise RuntimeError(self.bad_banks[name])
        return self.banks[name]

    def _read_bank(self, name):
        bnk = self.ps.read(bnk_path(name))
        wwiser = getattr(self.a, 'wwiser', None)
        if not wwiser:
            return BinBank(bnk), bnk
        with open(os.path.join(self.work, name + '.bnk'), 'wb') as f:
            f.write(bnk)
        # wwiser: run from our own work folder, the .pyz passed by path (never run inside its download folder)
        run_quiet([sys.executable, '-I', wwiser, '-d', 'xml', '-dn', name, name + '.bnk'], self.work)
        return Bank(os.path.join(self.work, name + '.xml')), bnk

    def why_absent(self, info):
        """None if the track is here, else 'no_bank', 'unreadable' or 'no_event' (the bank is an older one that does not
        have the track's event)."""
        if not info.get('bank') or not self.ps.has(bnk_path(info['bank'])):
            return 'no_bank'
        try:
            events = self.bank(info['bank'])[0].events()
        except Exception:
            return 'unreadable'
        wanted = [info[k] for k in ('event', 'riser') if info.get(k)]
        return None if all(fnv1(n) in events for n in wanted) else 'no_event'

    def present(self, info):
        return self.why_absent(info) is None

    def build(self, theme, info):
        bank, bnk = self.bank(info['bank'])
        sw_id = bank.event_target(fnv1(info['event']))
        bank.walk(sw_id)
        riser_id = None
        if info['riser']:
            riser_id = bank.event_target(fnv1(info['riser']))
            bank.walk(riser_id)
        return bank, bnk, build_manifest(bank, theme, info, sw_id, riser_id)

    def extract(self, theme, info):
        """Render into a temporary sibling folder and swap it in at the end: a failed or interrupted redo leaves the
        earlier copy of the track as it was."""
        a = self.a
        bank, bnk, m = self.build(theme, info)
        theme_dir = os.path.join(a.out, theme)
        if a.structure_only:
            os.makedirs(os.path.join(theme_dir, 'audio'), exist_ok=True)
            print('%s: %s (%s, %s)' % (theme, info['title'], info['bank'], m['type']), flush=True)
            render_all(bank, m, None, theme_dir, a, self.work)
            write_manifest_tmp(theme_dir, m)
            os.replace(os.path.join(theme_dir, MANIFEST_TMP), os.path.join(theme_dir, 'manifest.json'))
        else:
            # leading dot: never a track id. Neither folder may show a manifest.json while it is being filled.
            part = os.path.join(a.out, '.%s.partial' % theme)
            old = os.path.join(a.out, '.%s.old' % theme)
            recover(theme_dir, old)
            shutil.rmtree(part, ignore_errors=True)
            os.makedirs(os.path.join(part, 'audio'), exist_ok=True)
            try:
                pck = self.ps.read(pck_path(info['bank'])) if self.ps.has(pck_path(info['bank'])) else b''
                pidx = akpk_streams(pck) if pck else {}
                dec = Decoder(a.vgmstream, self.work, pck, pidx, bank_media(bnk))
                print('%s: %s (%s, %s)' % (theme, info['title'], info['bank'], m['type']), flush=True)
                render_all(bank, m, dec, part, a, self.work)
                m['renderer'] = RENDERER
                normalize_music.set_gain(m, theme)     # before the one write: never a track without its loudness
                write_manifest_tmp(part, m)
                swap_in(part, theme_dir, old)
            finally:
                shutil.rmtree(part, ignore_errors=True)
        print('wrote %s (%d nodes, %d notes)' % (os.path.join(theme_dir, 'manifest.json'), len(m['nodes']),
                                                 len(m['notes'])), flush=True)
        for n in m['notes']:
            print('note:', n)

    def discover_extra(self):
        """Battle events in the present music banks that the catalogue doesn't know (e.g. a newer jukebox DLC)."""
        known = {fnv1(v['event']) for v in THEMES.values()}
        extra = {}
        names = ['bgm_ingame'] + ['bgm_dlc_set_%02d%s' % (i, s) for i in range(1, 21) for s in ('', '_bst')]
        for b in names:
            if not self.ps.has(bnk_path(b)):
                continue
            try:
                evs = self.bank(b)[0].events()
            except Exception:
                continue                  # noted in self.warnings
            for n in range(1, 41):
                ev = 'play_jukebox_%02d_battle' % n
                if fnv1(ev) in evs and fnv1(ev) not in known:
                    extra['jukebox_%02d' % n] = dict(title='(jukebox %02d, title unknown)' % n, who='?', bank=b,
                                                     event=ev, riser=None, jukebox=n, conf='unknown')
        return extra


def write_manifest_tmp(folder, m):
    with open(os.path.join(folder, MANIFEST_TMP), 'w', encoding='utf-8') as f:
        json.dump(m, f, indent=1)


def recover(theme_dir, old):
    """Finish or undo a swap_in that was cut off (the process was killed between its steps)."""
    manifest = os.path.join(theme_dir, 'manifest.json')
    if os.path.isfile(os.path.join(old, 'manifest.json')):
        if not os.path.isdir(theme_dir):
            os.rename(old, theme_dir)
        elif not os.path.isfile(manifest) and os.path.isfile(os.path.join(theme_dir, MANIFEST_TMP)):
            os.replace(os.path.join(theme_dir, MANIFEST_TMP), manifest)
    if os.path.isfile(manifest):
        shutil.rmtree(old, ignore_errors=True)


def swap_in(part, theme_dir, old):
    """`part` (audio + manifest.json.tmp) becomes the track folder. The earlier folder is kept aside until that worked."""
    had = os.path.isdir(theme_dir)
    if had:
        shutil.rmtree(old, ignore_errors=True)
        try:
            os.rename(theme_dir, old)
        except OSError as e:
            raise RuntimeError('could not replace %s because something in it is open. Close Monster Hunter Wilds (and '
                               'any window showing that folder) and run this again; the earlier copy was left as it '
                               'was. (%s)' % (theme_dir, e))
    try:
        os.rename(part, theme_dir)
        os.replace(os.path.join(theme_dir, MANIFEST_TMP), os.path.join(theme_dir, 'manifest.json'))
    except OSError:
        if had:
            if os.path.isdir(theme_dir):
                os.rename(theme_dir, part)
            os.rename(old, theme_dir)
        raise
    if had:
        try:
            os.remove(os.path.join(old, 'manifest.json'))   # first: the mod must never list the old copy as a track
        except OSError:
            pass
        shutil.rmtree(old, ignore_errors=True)


def extracted_mb(out, theme):
    d = os.path.join(out, theme)
    if not os.path.isfile(os.path.join(d, 'manifest.json')):
        return None
    total = 0
    for root, _, files in os.walk(d):
        total += sum(os.path.getsize(os.path.join(root, f)) for f in files)
    return total / 1e6


def read_manifest(out, theme):
    """The track's manifest, or None if it is missing or cannot be read (cut off, not JSON, not an object)."""
    try:
        with open(os.path.join(out, theme, 'manifest.json'), encoding='utf-8') as f:
            m = json.load(f)
    except (OSError, ValueError, RecursionError):
        return None
    return m if isinstance(m, dict) else None


def is_complete(out, theme):
    """True only for a readable manifest with its loudness value and every audio file. Never raises."""
    m = read_manifest(out, theme)
    if m is None:
        return False
    try:
        if not isinstance(m['mix_gain_db'], (int, float)):
            return False
        stems = [s for n in m['nodes'].values() if n['type'] == 'segment' for s in n['stems'] if s.get('clips')]
        return bool(stems) and all(s.get('file') and os.path.isfile(os.path.join(out, theme, s['file']))
                                   for s in stems)
    except (AttributeError, KeyError, TypeError, ValueError, OSError):
        return False


def needs_redo(out, theme):
    """True for a finished track that an older renderer got wrong: it has overlapping clips and was made before they
    were mixed."""
    if not is_complete(out, theme):
        return False
    m = read_manifest(out, theme)
    try:
        if int(m.get('renderer') or 1) >= RENDERER:
            return False
        return any(clips_overlap(s.get('clips') or [], n['duration_ms'])
                   for n in m['nodes'].values() if n['type'] == 'segment' for s in n['stems'])
    except (AttributeError, KeyError, TypeError, ValueError):
        return False


def do_list(s, out):
    themes = dict(THEMES)
    themes.update(s.discover_extra())
    rows, missing, total = [], [], 0.0
    for tid, info in themes.items():
        why = s.why_absent(info)
        if why:
            missing.append((tid, info, ABSENT_TEXT[why]))
            continue
        try:
            _, _, m = s.build(tid, info)
            d = describe(m)
        except Exception as e:
            s.warnings.append('skipped %s: %s: %s' % (tid, type(e).__name__, e))
            missing.append((tid, info, 'could not be read'))
            continue
        have = extracted_mb(out, tid)
        total += d['est_mb']
        rows.append((tid, info, d, have))
    print('%-30s %-36s %3s %-8s %6s %-44s %8s %9s  %-20s %s' % (
        'id', 'title', 'jb', 'type', 'bpm', 'structure', 'est MB', 'extracted', 'bank', 'title confidence'))
    for tid, info, d, have in rows:
        print('%-30s %-36s %3s %-8s %6.1f %-44s %8.0f %9s  %-20s %s' % (
            tid, info['title'][:36], info.get('jukebox', '') or '', d['type'], d['tempo'] or 0, d['structure'][:44],
            d['est_mb'], '%.0f MB' % have if have is not None else '-', info['bank'], info['conf']))
        if len(d['structure']) > 44:
            print('%-30s %s' % ('', d['structure']))
    print('\n%d battle tracks present, estimated %.0f MB as FLAC in total' % (len(rows), total))
    for tid, info, why in missing:
        print('not available: %s (%s%s): %s' % (info['title'], tid,
                                                ', jukebox %02d' % info['jukebox'] if info.get('jukebox') else '', why))
    return rows


def print_warnings(s, done):
    """Print the session's warnings that have not been printed yet; returns how many there are now."""
    for w in s.warnings[done:]:
        print('warning:', w, flush=True)
    return len(s.warnings)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--theme', help='track id (see --list) or alias: %s' % ', '.join(sorted(ALIASES)))
    ap.add_argument('--all-battle', action='store_true', help='extract every battle track present (skips finished ones)')
    ap.add_argument('--force', action='store_true', help='with --all-battle: redo finished tracks too')
    ap.add_argument('--list', action='store_true', help='list every battle track in this install with sizes')
    ap.add_argument('--dmc5', help='DMC5 folder (default: found through Steam)')
    ap.add_argument('--out', help='output folder (default: the Wilds music folder)')
    ap.add_argument('--format', choices=['ogg', 'flac'], default='ogg',
                    help='ogg = Ogg Vorbis (Compressed, default), flac = lossless (Original quality)')
    ap.add_argument('--quality', type=float, default=6, help='with --format ogg: libvorbis -q:a (default 6)')
    ap.add_argument('--structure-only', action='store_true', help='manifest only, no audio')
    ap.add_argument('--keep-work', action='store_true', help='keep the work folder (banks)')
    ap.add_argument('--wwiser', help='dev only: wwiser.pyz, to read the banks through its XML dump')
    ap.add_argument('--vgmstream', help='vgmstream-cli.exe (default: bin\\vgmstream next to the tool)')
    ap.add_argument('--oggenc', help='dhw_oggenc.exe (default: bin next to the tool)')
    a = ap.parse_args()
    if not (a.list or a.theme or a.all_battle):
        ap.error('give --list, --theme ID or --all-battle')
    a.dmc5 = a.dmc5 or locate.find_dmc5()
    if not a.dmc5:
        ap.error('DMC5 not found through Steam: give --dmc5')
    if not a.out:
        wilds = locate.find_wilds()
        if not wilds:
            ap.error('Monster Hunter Wilds not found: give --out')
        a.out = locate.music_dir(wilds)
    a.vgmstream = a.vgmstream or locate.find_vgmstream()
    a.oggenc = a.oggenc or locate.find_oggenc()
    if is_inside(a.out, a.dmc5):
        ap.error('the output folder must not be inside the DMC5 folder')
    audio = not (a.list or a.structure_only)
    for tool, need in (('wwiser', a.wwiser), ('vgmstream', a.vgmstream if audio else None),
                       ('dhw_oggenc', a.oggenc if audio else None)):
        if tool != 'wwiser' and audio and not need:
            ap.error('%s not found (expected next to the tool, or give --%s)' % (tool, tool.replace('dhw_', '')))
        if need and not os.path.isfile(need):
            ap.error('%s not found: %s' % (tool, need))
    low_priority()
    work = tempfile.mkdtemp(prefix='dhw_music_')
    failed = []
    try:
        s = Session(a, work)
        shown = print_warnings(s, 0)
        if a.list:
            do_list(s, a.out)
            print_warnings(s, shown)
            return 0
        if a.theme:
            tid = ALIASES.get(a.theme, a.theme)
            themes = dict(THEMES)
            if tid not in themes:
                themes.update(s.discover_extra())
            if tid not in themes:
                ap.error('unknown track id %s (see --list)' % a.theme)
            why = s.why_absent(themes[tid])
            if why:
                print_warnings(s, shown)
                raise SystemExit('%s: %s (bank %s)' % (tid, ABSENT_TEXT[why], themes[tid]['bank']))
            s.extract(tid, themes[tid])
        else:
            themes = dict(THEMES)
            themes.update(s.discover_extra())
            for tid, info in themes.items():
                why = s.why_absent(info)
                shown = print_warnings(s, shown)
                if why:
                    print('skip %s: %s' % (tid, ABSENT_TEXT[why]))
                    continue
                if not a.force and not a.structure_only and is_complete(a.out, tid) and not needs_redo(a.out, tid):
                    print('skip %s: already extracted' % tid)
                    continue
                try:
                    s.extract(tid, info)
                except Exception as e:  # one broken track shouldn't lose the others
                    failed.append(tid)
                    print('%s: FAILED: %s' % (tid, e), flush=True)
        print_warnings(s, shown)
    finally:
        if a.keep_work:
            print('work folder kept:', work)
        else:
            shutil.rmtree(work, ignore_errors=True)
    if failed:
        print('did not finish: %s' % ', '.join(failed))
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
