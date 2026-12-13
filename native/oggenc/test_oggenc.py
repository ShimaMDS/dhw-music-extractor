"""Acceptance test for dhw_oggenc.exe (docs/spec-public.md section B).

    py -3.14 -I test_oggenc.py [--ffmpeg EXE] [--music DIR] [--scratch DIR] [--count 10] [--exe EXE]

Picks stems from the live music folder (read-only), makes WAVs from them with the dev ffmpeg into the scratch folder,
then per stem checks:
  Ogg q6: equal frame count after an ffmpeg decode, start lag 0 (the cross-correlation of compress_music.py),
          last Ogg page granule == frames, stats within 0.05 dB of ffmpeg volumedetect (and of numpy, tighter),
          size within 10 % of ffmpeg's libvorbis -q:a 6.
  FLAC:   ffmpeg decodes to PCM byte-identical to the WAV; 4-channel stems are reported as quad.
Prints one line per stem and `ok` at the end; exits non-zero on any failure. dhw_oggenc itself never needs ffmpeg.
"""
import argparse
import glob
import importlib.util
import json
import os
import re
import struct
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.normpath(os.path.join(HERE, '..', '..'))
DEF_EXE = os.path.join(HERE, 'build', 'dhw_oggenc.exe')
def _dev_ffmpeg():
    """DHW_FFMPEG, else "ffmpeg" in the repo's git-ignored dev_paths.local.json, else ffmpeg on PATH."""
    p = os.environ.get('DHW_FFMPEG')
    if not p:
        try:
            with open(os.path.join(REPO, 'dev_paths.local.json'), encoding='utf-8') as f:
                p = json.load(f).get('ffmpeg')
        except (OSError, ValueError):
            p = None
    return p or 'ffmpeg'


DEF_FFMPEG = _dev_ffmpeg()
DEF_MUSIC = os.path.normpath(os.path.join(REPO, '..', '..', 'reframework', 'data', 'DevilHunterWilds', 'music'))
DEF_SCRATCH = os.path.join(tempfile.gettempdir(), 'dhw_oggenc_test')
TOL_DB = 0.05
SIZE_TOL = 0.10


def load_compress():
    spec = importlib.util.spec_from_file_location('compress_music', os.path.join(REPO, 'extractor', 'compress_music.py'))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def run(cmd, **kw):
    return subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kw)


def probe_channels(ff, path):
    r = run([ff, '-hide_banner', '-i', path])
    m = re.search(r'Audio: .*?, (\d+) Hz, ([^,]+),', r.stderr.decode(errors='replace'))
    layout = m.group(2).strip() if m else '?'
    ch = {'mono': 1, 'stereo': 2, '4.0': 4, 'quad': 4}.get(layout)
    if ch is None:
        m2 = re.match(r'(\d+) channels', layout)
        ch = int(m2.group(1)) if m2 else 0
    return ch, layout


def pick_stems(ff, music, count):
    """Spread over the tracks: the smallest stems of each track first, mixing 4-channel and stereo ones."""
    quad, other = [], []
    for tdir in sorted(glob.glob(os.path.join(music, '*', 'audio'))):
        files = sorted(glob.glob(os.path.join(tdir, '*.flac')), key=os.path.getsize)
        for f in files[:2]:
            if os.path.getsize(f) > 25_000_000:
                continue
            ch, _ = probe_channels(ff, f)
            (quad if ch == 4 else other).append((f, ch))
    want_other = min(len(other), max(2, count // 4))
    picked = []
    # round-robin over tracks: take every k-th stem so the picks come from different tracks
    def spread(lst, n):
        if n <= 0 or not lst:
            return []
        step = max(1, len(lst) // n)
        return lst[::step][:n]
    picked = spread(other, want_other)
    picked += spread(quad, count - len(picked))
    return picked[:count]


def ogg_last_granule(path):
    data = open(path, 'rb').read()
    i = data.rfind(b'OggS')
    if i < 0:
        return None
    return struct.unpack_from('<q', data, i + 6)[0]


def dec_pcm(ff, path):
    r = run([ff, '-hide_banner', '-loglevel', 'error', '-i', path, '-f', 's16le', '-'])
    if r.returncode:
        raise RuntimeError('decode %s: %s' % (path, r.stderr.decode(errors='replace')[-300:]))
    return r.stdout


def volumedetect(ff, wav):
    r = run([ff, '-hide_banner', '-i', wav, '-af', 'volumedetect', '-f', 'null', '-'])
    t = r.stderr.decode(errors='replace')
    mean = float(re.search(r'mean_volume:\s*(-?[\d.]+) dB', t).group(1))
    peak = float(re.search(r'max_volume:\s*(-?[\d.]+) dB', t).group(1))
    return mean, peak


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--ffmpeg', default=DEF_FFMPEG)
    ap.add_argument('--music', default=DEF_MUSIC)
    ap.add_argument('--scratch', default=DEF_SCRATCH)
    ap.add_argument('--exe', default=DEF_EXE)
    ap.add_argument('--count', type=int, default=10)
    a = ap.parse_args()
    import numpy as np
    cm = load_compress()
    ff = a.ffmpeg
    for p, what in ((a.exe, 'dhw_oggenc.exe (run build.ps1)'), (ff, 'ffmpeg'), (a.music, 'music folder')):
        if not os.path.exists(p):
            print('missing %s: %s' % (what, p))
            return 2
    os.makedirs(a.scratch, exist_ok=True)
    stems = pick_stems(ff, a.music, a.count)
    if len(stems) < a.count:
        print('only %d stems found' % len(stems))
        return 2
    fails = 0
    print('%-34s %2s %9s %8s %8s %6s %6s %5s %s' % ('stem', 'ch', 'frames', 'ogg KB', 'ref KB', 'dMean', 'dPeak', 'lag', 'flac'))
    for n, (flac, ch) in enumerate(stems):
        tag = '%s/%s' % (os.path.basename(os.path.dirname(os.path.dirname(flac)))[:20], os.path.splitext(os.path.basename(flac))[0])
        base = os.path.join(a.scratch, 'stem%02d' % n)
        wav, ogg, ref, fl = base + '.wav', base + '.ogg', base + '_ref.ogg', base + '.flac'
        errs = []
        r = run([ff, '-hide_banner', '-loglevel', 'error', '-y', '-i', flac, '-c:a', 'pcm_s16le', wav])
        if r.returncode:
            print('%s: wav failed: %s' % (tag, r.stderr.decode(errors='replace')[-200:]))
            fails += 1
            continue
        pcm_in = dec_pcm(ff, wav)
        frames = len(pcm_in) // (2 * ch)

        # ---- Ogg
        r = run([a.exe, wav, ogg])
        if r.returncode:
            errs.append('oggenc failed: ' + r.stderr.decode(errors='replace').strip())
            print('%-34s FAIL %s' % (tag, '; '.join(errs)))
            fails += 1
            continue
        info = json.loads(r.stdout.decode().strip())
        if info['frames'] != frames or info['channels'] != ch:
            errs.append('json frames/channels %s/%s vs %s/%s' % (info['frames'], info['channels'], frames, ch))
        dec = dec_pcm(ff, ogg)
        nf = len(dec) // (2 * ch)
        if nf != frames:
            errs.append('decoded frames %d vs %d' % (nf, frames))
        lag = cm.start_lag_fast(pcm_in, dec, ch) if nf and frames else None
        if lag not in (0, None):
            errs.append('start lag %s' % lag)
        gran = ogg_last_granule(ogg)
        if gran != frames:
            errs.append('last granule %s vs %d frames' % (gran, frames))
        vm, vp = volumedetect(ff, wav)
        # volumedetect prints one decimal, so compare against the rounded value of ours (<= 0.05 apart by definition)
        dm, dp = round(info['mean_db'], 1) - vm, round(info['peak_db'], 1) - vp
        if abs(dm) > TOL_DB + 1e-6 or abs(dp) > TOL_DB + 1e-6:
            errs.append('stats dMean %.3f dPeak %.3f' % (dm, dp))
        x = np.frombuffer(pcm_in, dtype=np.int16).astype(np.float64)
        nm = 10 * np.log10(np.mean(x * x) / 32768.0 ** 2)
        npk = 20 * np.log10(np.max(np.abs(x)) / 32768.0)
        if abs(nm - info['mean_db']) > 0.001 or abs(npk - info['peak_db']) > 0.001:
            errs.append('stats vs numpy: mean %.4f/%.4f peak %.4f/%.4f' % (info['mean_db'], nm, info['peak_db'], npk))
        af = ['-af', 'channelmap=map=0|1|2|3:channel_layout=quad'] if ch == 4 else []
        r = run([ff, '-hide_banner', '-loglevel', 'error', '-y', '-i', wav] + af + ['-c:a', 'libvorbis', '-q:a', '6', ref])
        if r.returncode:
            errs.append('reference encode failed')
            ref_sz = 0
        else:
            ref_sz = os.path.getsize(ref)
            if abs(os.path.getsize(ogg) - ref_sz) > SIZE_TOL * ref_sz:
                errs.append('size %d vs ffmpeg %d (%.1f %%)' % (os.path.getsize(ogg), ref_sz,
                                                                 100.0 * (os.path.getsize(ogg) - ref_sz) / ref_sz))

        # ---- FLAC
        fl_state = 'ok'
        r = run([a.exe, '--flac', wav, fl])
        if r.returncode:
            errs.append('flac encode failed: ' + r.stderr.decode(errors='replace').strip())
            fl_state = 'FAIL'
        else:
            if dec_pcm(ff, fl) != pcm_in:
                errs.append('FLAC not byte-identical')
                fl_state = 'FAIL'
            cch, layout = probe_channels(ff, fl)
            if ch == 4 and layout != 'quad':
                errs.append('FLAC layout %s, wanted quad' % layout)
                fl_state = 'FAIL'
            fl_state = '%s %s %dKB' % (fl_state, layout, os.path.getsize(fl) // 1024)
        # --stats-only must agree
        r = run([a.exe, '--stats-only', wav])
        if r.returncode or json.loads(r.stdout.decode()) != info:
            errs.append('--stats-only differs')

        print('%-34s %2d %9d %8d %8d %+6.2f %+6.2f %5s %s%s' % (
            tag, ch, frames, os.path.getsize(ogg) // 1024, ref_sz // 1024, dm, dp, lag, fl_state,
            ('   FAIL: ' + '; '.join(errs)) if errs else ''))
        if errs:
            fails += 1
        else:
            for p in (wav, ogg, ref, fl):
                try:
                    os.remove(p)
                except OSError:
                    pass
    if fails:
        print('%d of %d stems FAILED' % (fails, len(stems)))
        return 1
    print('ok')
    return 0


if __name__ == '__main__':
    sys.exit(main())
