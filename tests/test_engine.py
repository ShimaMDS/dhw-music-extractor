"""Tests of the real extraction code on small synthetic data: rendering, the decode check, the manifest, the swap, the
pak / bank reader and the FLAC cleanup. Needs dhw_oggenc.exe (build it: native\\oggenc\\build.ps1); vgmstream is faked.
Prints `ok`; exits non-zero on failure."""
import array
import contextlib
import io
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import types
import wave

HERE = os.path.dirname(os.path.abspath(__file__))
EXTRACTOR = os.path.join(HERE, '..', 'extractor')
sys.path.insert(0, EXTRACTOR)
import compress_music as cm  # noqa: E402
import extract_dmc5_music as em  # noqa: E402
import locate  # noqa: E402
import stemcheck  # noqa: E402

RATE = 48000


def write_wav(path, rate, ch, data):
    with wave.open(path, 'wb') as w:
        w.setnchannels(ch)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(data.tobytes())


def const(value, ms, ch=2):
    return array.array('h', [value]) * (int(RATE * ms / 1000) * ch)


class Sources:
    """Stands in for Decoder in render_track."""

    def __init__(self, sources, ch=2):
        self.s, self.ch = sources, ch

    def get(self, wem, expected_ms=None):
        return RATE, self.ch, self.s[wem]


def clip(source, play_at, dur, begin=0.0, end=0.0):
    return dict(subtrack=0, source=source, play_at_ms=play_at, begin_trim_ms=begin, end_trim_ms=end,
                src_duration_ms=dur)


def track(clips, automation=(), loop=False):
    return dict(id=10, subtracks=1, track_type='Normal', clips=clips, automation=list(automation),
                props={'Loop': 0} if loop else {}, rtpc=[])


def frame(data, ms, ch=2):
    return data[int(ms * RATE / 1000) * ch]


def test_render():
    src = {1: const(1000, 100), 2: const(2000, 100)}
    # abutting clips: each keeps its own samples
    _, _, out = em.render_track(Sources(src), track([clip(1, 0, 100), clip(2, 100, 100)]), 250, [])
    assert out == const(1000, 100) + const(2000, 100) + const(0, 50), 'abutting'
    # overlap 50..100 ms: the two are added, nothing is cut off
    _, _, out = em.render_track(Sources(src), track([clip(1, 0, 100), clip(2, 50, 100)]), 200, [])
    assert out == const(1000, 50) + const(3000, 50) + const(2000, 50) + const(0, 50), 'overlap'
    # ...also when the later clip in the list is the earlier one in time
    _, _, out2 = em.render_track(Sources(src), track([clip(2, 50, 100), clip(1, 0, 100)]), 200, [])
    assert out2 == out, 'order'
    # crossfade: each clip is faded in its own buffer, then added (a linear crossfade of two equal signals is flat)
    fades = [dict(clip=0, type='FadeOut', points=[[0.05, 1.0, 'Linear'], [0.1, 0.0, 'Linear']]),
             dict(clip=1, type='FadeIn', points=[[0.0, 0.0, 'Linear'], [0.05, 1.0, 'Linear']])]
    same = {1: const(10000, 100), 2: const(10000, 100)}
    _, _, out = em.render_track(Sources(same), track([clip(1, 0, 100), clip(2, 50, 100)], fades), 150, [])
    assert max(abs(v - 10000) for v in out) <= 2, (min(out), max(out))
    # int16 saturation, both signs, on every channel
    for v, lim in ((30000, 32767), (-30000, -32768)):
        s = {1: const(v, 100, 4), 2: const(v, 100, 4)}
        _, _, out = em.render_track(Sources(s, 4), track([clip(1, 0, 100), clip(2, 50, 100)]), 150, [])
        assert frame(out, 25, 4) == v and frame(out, 75, 4) == lim and frame(out, 125, 4) == v, (v, frame(out, 75, 4))
        assert len(out) == 150 * 48 * 4
    # three clips on top of each other, and a looped one
    s = {1: const(100, 40), 2: const(10, 100), 3: const(1, 100)}
    _, _, out = em.render_track(Sources(s), track([clip(1, 0, 120), clip(2, 20, 100), clip(3, 40, 100)], loop=True),
                                150, [])
    assert [frame(out, t) for t in (10, 30, 60, 130, 145)] == [100, 110, 111, 1, 0], 'three'
    # which stems count as overlapping
    assert em.clips_overlap([clip(1, 0, 100), clip(2, 50, 100)], 200)
    assert not em.clips_overlap([clip(1, 0, 100), clip(2, 100, 100)], 200)
    assert not em.clips_overlap([clip(1, 0, 100), clip(2, 99.95, 100)], 200)      # rounding, not a crossfade
    assert not em.clips_overlap([clip(1, 0, 100), clip(2, 50, 100, begin=50)], 200)
    assert not em.clips_overlap([clip(1, 0, 100), dict(clip(2, 50, 100), subtrack=1)], 200)


def fake_vgmstream(lengths):
    """A replacement for run_quiet: writes a WAV of lengths[wem] ms (None: nothing; 'cut': header says more than is
    there), exit code 0 either way, like vgmstream-cli."""
    def run(cmd, cwd):
        dst, src = cmd[2], cmd[3]
        ms = lengths[int(os.path.basename(src)[:-4])]
        if ms is None:
            return
        cut = isinstance(ms, tuple)
        write_wav(dst, RATE, 2, const(500, ms[0] if cut else ms))
        if cut:
            with open(dst, 'r+b') as f:
                f.truncate(os.path.getsize(dst) // 2)
    return run


def test_decoder(tmp):
    real = em.run_quiet
    try:
        em.run_quiet = fake_vgmstream({1: 1000, 2: 400, 3: (1000,), 4: None})
        dec = em.Decoder('vgm', tmp, b'x' * 10, {5: (5, 20)}, {1: b'a', 2: b'b', 3: b'c', 4: b'd'})
        assert len(dec.get(1, 1000.4)[2]) == 2 * RATE
        for wem, expect in ((2, 'DMC5 says 1.000 s'), (3, 'shorter than its header'), (4, 'did not decode'),
                            (5, 'sound package is cut off')):
            try:
                dec.get(wem, 1000.0)
            except RuntimeError as e:
                assert expect in str(e) and 'disk may be full' in str(e) and 'damaged' in str(e), (wem, str(e))
            else:
                raise AssertionError('WEM %d was accepted' % wem)
        try:
            dec.get(2, 1000.0)          # from the cache: still checked
        except RuntimeError:
            pass
        else:
            raise AssertionError('cached short audio accepted')
        assert [n for n in os.listdir(tmp) if n.endswith(('.wem', '.wav'))] == []
    finally:
        em.run_quiet = real


def fake_session(out, work, oggenc, wem_ms, fmt='ogg'):
    """The real Session.extract / render_all / write_audio on a one-segment track with two overlapping clips."""
    s = object.__new__(em.Session)
    s.a = types.SimpleNamespace(out=out, vgmstream='vgm', oggenc=oggenc, format=fmt, quality=6.0, structure_only=False)
    s.work, s.warnings = work, []
    s.ps = types.SimpleNamespace(has=lambda p: False, read=None)
    tr = track([clip(1, 0, 1000), clip(2, 800, 1000)])
    bank = types.SimpleNamespace(nodes={10: tr})

    def build(theme, info):
        m = dict(format='dhw-music-1', theme=theme, type='straight', notes=[],
                 nodes={'1': dict(type='segment', duration_ms=1800.0, stems=[dict(track=10)])})
        return bank, b'', m
    s.build = build
    em.bank_media = lambda data: {1: b'a', 2: b'b'}
    em.run_quiet = fake_vgmstream(wem_ms)
    return s


def snapshot(folder):
    out = {}
    for root, _, files in os.walk(folder):
        for f in files:
            with open(os.path.join(root, f), 'rb') as fh:
                out[os.path.relpath(os.path.join(root, f), folder)] = fh.read()
    return out


def test_extract(tmp, oggenc):
    out, work = os.path.join(tmp, 'music'), os.path.join(tmp, 'work')
    os.makedirs(work)
    real = em.run_quiet, em.bank_media
    info = dict(title='T', bank='bgm_x')
    good = {1: 1000, 2: 1000}
    try:
        fake_session(out, work, oggenc, good).extract('trk', info)
        d = os.path.join(out, 'trk')
        with open(os.path.join(d, 'manifest.json'), encoding='utf-8') as f:
            m = json.load(f)
        assert m['renderer'] == em.RENDERER and isinstance(m['mix_gain_db'], float) and m['loudness'], m
        assert em.is_complete(out, 'trk') and not em.needs_redo(out, 'trk')
        assert os.listdir(out) == ['trk'] and sorted(os.listdir(d)) == ['audio', 'manifest.json'], os.listdir(out)
        first = snapshot(d)

        # a redo that fails (short decode), and one that is interrupted: the earlier copy stays byte for byte
        for lengths, error in (({1: 1000, 2: 300}, RuntimeError),):
            try:
                fake_session(out, work, oggenc, lengths).extract('trk', info)
            except error:
                pass
            else:
                raise AssertionError('short audio extracted')
        s = fake_session(out, work, oggenc, good)

        def stop(*a):
            raise KeyboardInterrupt
        real_render = em.render_all
        em.render_all = stop
        try:
            s.extract('trk', info)
        except KeyboardInterrupt:
            pass
        finally:
            em.render_all = real_render
        assert snapshot(d) == first and os.listdir(out) == ['trk'] and em.is_complete(out, 'trk'), os.listdir(out)

        # the game holds a stem open: nothing is half replaced
        stem = os.path.join(d, 'audio', os.listdir(os.path.join(d, 'audio'))[0])
        with open(stem, 'rb'):
            try:
                fake_session(out, work, oggenc, good, 'flac').extract('trk', info)
            except RuntimeError as e:
                assert 'is open' in str(e), e
            else:
                assert os.name != 'nt', 'replaced a folder with an open file'
        if os.name == 'nt':
            assert snapshot(d) == first and os.listdir(out) == ['trk'], os.listdir(out)

        # a redo that works replaces the whole folder, other format included
        fake_session(out, work, oggenc, good, 'flac').extract('trk', info)
        assert os.listdir(os.path.join(d, 'audio')) == ['1_0.flac'] and em.is_complete(out, 'trk')
        assert os.listdir(out) == ['trk']

        # killed between the swap's steps: the next run restores or finishes it
        old = os.path.join(out, '.trk.old')
        os.rename(d, old)
        em.recover(d, old)
        assert em.is_complete(out, 'trk') and os.listdir(out) == ['trk']
        shutil.copytree(d, old)
        os.rename(os.path.join(d, 'manifest.json'), os.path.join(d, 'manifest.json.tmp'))
        em.recover(d, old)
        assert em.is_complete(out, 'trk') and os.listdir(out) == ['trk']

        # --force over a cut manifest works
        with open(os.path.join(d, 'manifest.json'), 'wb') as f:
            f.write(b'{"nodes": {')
        assert not em.is_complete(out, 'trk')
        fake_session(out, work, oggenc, good).extract('trk', info)
        assert em.is_complete(out, 'trk')

        # an old render with overlapping clips is offered again; one without overlaps is not
        with open(os.path.join(d, 'manifest.json'), encoding='utf-8') as f:
            m = json.load(f)
        del m['renderer']
        for clips, want in ((m['nodes']['1']['stems'][0]['clips'], True), ([clip(1, 0, 1000)], False)):
            m['nodes']['1']['stems'][0]['clips'] = clips
            with open(os.path.join(d, 'manifest.json'), 'w', encoding='utf-8') as f:
                json.dump(m, f)
            assert em.is_complete(out, 'trk') and em.needs_redo(out, 'trk') == want, want
    finally:
        em.run_quiet, em.bank_media = real


def test_is_complete(tmp):
    d = os.path.join(tmp, 'odd')
    os.makedirs(d)
    cases = [b'', b'{', b'\xff\xfe\x00', b'[]', b'null', b'5', b'{}', b'{"nodes": 1}', b'{"mix_gain_db": 1}',
             b'{"mix_gain_db": 1, "nodes": []}', b'{"mix_gain_db": 1, "nodes": {"1": 2}}',
             b'{"mix_gain_db": 1, "nodes": {"1": {"type": "segment", "stems": 3}}}',
             b'{"mix_gain_db": 1, "nodes": {"1": {"type": "segment", "stems": [{"clips": [1], "file": 7}]}}}',
             b'[' * 100000]
    for data in cases:
        with open(os.path.join(d, 'manifest.json'), 'wb') as f:
            f.write(data)
        assert em.is_complete(tmp, 'odd') is False and em.needs_redo(tmp, 'odd') is False, data[:60]
        assert cm.remove_leftover_flacs(d) == (0, 0)
    # no loudness value = not complete
    open(os.path.join(d, 'a.ogg'), 'wb').close()
    m = {'nodes': {'1': {'type': 'segment', 'stems': [{'clips': [1], 'file': 'a.ogg'}]}}}
    for gain, want in ((None, False), (0.0, True)):
        if gain is not None:
            m['mix_gain_db'] = gain
        with open(os.path.join(d, 'manifest.json'), 'w', encoding='utf-8') as f:
            json.dump(m, f)
        assert em.is_complete(tmp, 'odd') is want, gain


def test_leftover_flacs(tmp, oggenc):
    music = os.path.join(tmp, 'cm')
    d = os.path.join(music, 'trk', 'audio')
    os.makedirs(d)
    nodes = {}
    for i in range(2):
        wav = os.path.join(tmp, 's.wav')
        write_wav(wav, RATE, 2, const(3000 + i, 500))
        stemcheck.encode(oggenc, wav, os.path.join(d, '%d.flac' % i), 'flac')
        nodes[str(i)] = dict(type='segment', duration_ms=500, stems=[dict(file='audio/%d.flac' % i)])
    mpath = os.path.join(music, 'trk', 'manifest.json')
    with open(mpath, 'w', encoding='utf-8') as f:
        json.dump(dict(nodes=nodes), f)
    os.makedirs(os.path.join(music, 'bad'))
    with open(os.path.join(music, 'bad', 'manifest.json'), 'wb') as f:
        f.write(b'{"nodes"')
    args = ['--all', '--music-dir', music, '--delete-flac', '--oggenc', oggenc]
    held = open(os.path.join(d, '0.flac'), 'rb')       # the game has one open
    try:
        with contextlib.redirect_stdout(io.StringIO()) as text:
            code = cm.main(args)
    finally:
        held.close()
    assert code == 1 and 'bad: not converted' in text.getvalue(), text.getvalue()     # the bad one is reported only
    with open(mpath, encoding='utf-8') as f:
        assert [s['file'] for _, s in cm.stems_of(json.load(f))] == ['audio/0.ogg', 'audio/1.ogg']
    if os.name == 'nt':
        assert sorted(os.listdir(d)) == ['0.flac', '0.ogg', '1.ogg'], os.listdir(d)
        assert 'in use' in text.getvalue(), text.getvalue()
        with contextlib.redirect_stdout(io.StringIO()) as text:
            cm.main(['--theme', 'trk'] + args[1:])
        assert 'removed 1 FLAC' in text.getvalue(), text.getvalue()
    assert sorted(os.listdir(d)) == ['0.ogg', '1.ogg'], os.listdir(d)
    # a FLAC whose .ogg doesn't verify is kept
    shutil.copyfile(os.path.join(d, '0.ogg'), os.path.join(d, '1.ogg'))
    wav = os.path.join(tmp, 's.wav')
    write_wav(wav, RATE, 2, const(1, 700))
    stemcheck.encode(oggenc, wav, os.path.join(d, '1.flac'), 'flac')
    assert cm.remove_leftover_flacs(os.path.join(music, 'trk')) == (0, 1) and os.path.isfile(os.path.join(d, '1.flac'))


def write_pak(path, files, flags=0, cut=False):
    """A KPKA v4 pak with stored (uncompressed) files {name: bytes}."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    head = struct.pack('<4sBBHII', b'KPKA', 4, 0, flags, 1000 if cut else len(files), 0)
    off = 16 + 48 * len(files)
    table = body = b''
    for name, data in files.items():
        hl, hu = em.path_key(name)
        table += struct.pack('<IIQQQQQ', hl, hu, off + len(body), len(data), len(data), 0, 0)
        body += data
    blob = head + table + body + b'\0' * 1000
    with open(path, 'wb') as f:
        f.write(blob)


def bank_bytes(events):
    """A Wwise v125 bank holding the named events, each playing one object."""
    objs = []

    def obj(kind, oid, body=b''):
        objs.append(struct.pack('<BII', kind, 4 + len(body), oid) + body)
    for i, name in enumerate(events):
        obj(2, 1000 + i)                                             # the target
        obj(3, 2000 + i, struct.pack('<HI', 0x0403, 1000 + i))       # play action
        obj(4, em.fnv1(name), struct.pack('<BI', 1, 2000 + i))       # event
    hirc = struct.pack('<I', len(objs)) + b''.join(objs)
    return (b'BKHD' + struct.pack('<IIIII', 16, 125, 1, 0, 0) + b'HIRC' + struct.pack('<I', len(hirc)) + hirc)


def test_paks_and_banks(tmp):
    root = os.path.join(tmp, 'dmc5')
    ingame = ['play_%s_%s' % (c, k) for c in 'ndv' for k in ('battle', 'infinite_riser')]
    write_pak(os.path.join(root, 're_chunk_000.pak'), {
        em.bnk_path('bgm_ingame'): bank_bytes(ingame),
        em.bnk_path('bgm_dlc_set_01'): b'not a bank at all',
        em.bnk_path('bgm_dlc_set_02'): bank_bytes(['play_jukebox_04_battle', 'play_jukebox_20_battle'])})
    write_pak(os.path.join(root, 're_chunk_000.pak.patch_001.pak'), {'x': b'y'}, cut=True)
    write_pak(os.path.join(root, 're_chunk_000.pak.patch_002.pak'), {'x': b'y'}, flags=8)
    write_pak(os.path.join(root, '941955', 're_dlc_000.pak'), {em.bnk_path('bgm_dlc_set_03'): b'BKHD\xff\xff\0\0'})
    s = em.Session(types.SimpleNamespace(dmc5=root, wwiser=None), tmp)
    assert s.ps.files_read == ['re_chunk_000.pak', os.path.join('941955', 're_dlc_000.pak')], s.ps.files_read
    assert len(s.warnings) == 2 and 'patch_001' in s.warnings[0] and 'patch_002' in s.warnings[1], s.warnings
    extra = s.discover_extra()                    # two banks are broken: skipped, the rest still works
    assert list(extra) == ['jukebox_20'], extra
    assert [w for w in s.warnings if 'bgm_dlc_set_01' in w] and [w for w in s.warnings if 'bgm_dlc_set_03' in w]
    n = len(s.warnings)
    why = {t: s.why_absent(em.THEMES[t]) for t in ('nero', 'vm', 'vergil', 'dmc1_public_enemy', 'dmc2_fire_away',
                                                   'dmc3_battle_1')}
    assert why == {'nero': None, 'vm': 'no_event', 'vergil': 'no_bank', 'dmc1_public_enemy': 'unreadable',
                   'dmc2_fire_away': None, 'dmc3_battle_1': 'unreadable'}, why
    assert not s.present(em.THEMES['vm']) and len(s.warnings) == n, 'each bank is warned about once'
    assert 'update file' in em.ABSENT_TEXT['no_event']
    try:
        em.PakSet(os.path.join(tmp, 'nothing'))
    except RuntimeError as e:
        assert 'no DMC5 paks' in str(e)
    else:
        raise AssertionError('empty folder accepted')


def test_priority():
    code = ('import sys, ctypes; from ctypes import wintypes; sys.path.insert(0, sys.argv[1]); import stemcheck\n'
            'assert stemcheck.low_priority()\n'
            'k = ctypes.WinDLL("kernel32"); k.GetCurrentProcess.restype = wintypes.HANDLE\n'
            'k.GetPriorityClass.argtypes = [wintypes.HANDLE]\n'
            'print(hex(k.GetPriorityClass(k.GetCurrentProcess())))')
    r = subprocess.run([sys.executable, '-I', '-c', code, EXTRACTOR], capture_output=True, text=True)
    assert r.stdout.strip() == '0x4000', (r.stdout, r.stderr)


def main():
    oggenc = locate.find_oggenc()
    if not oggenc:
        print('FAIL dhw_oggenc.exe not found: build it first (native\\oggenc\\build.ps1)')
        sys.exit(1)
    test_render()
    if os.name == 'nt':
        test_priority()
    with tempfile.TemporaryDirectory() as tmp:
        for name, fn, args in (('dec', test_decoder, ()), ('ex', test_extract, (oggenc,)), ('ic', test_is_complete, ()),
                               ('left', test_leftover_flacs, (oggenc,)), ('pak', test_paks_and_banks, ())):
            d = os.path.join(tmp, name)
            os.makedirs(d)
            with contextlib.redirect_stdout(io.StringIO()):
                fn(d, *args)
    print('ok')


if __name__ == '__main__':
    try:
        main()
    except AssertionError as e:
        print('FAIL', repr(e))
        sys.exit(1)
