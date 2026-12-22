"""Devil Hunter - Wilds (B4): convert extracted DMC5 music stems from FLAC to Ogg Vorbis, gapless-checked.

    python -I compress_music.py --all | --theme ID [--music-dir DIR] [--quality 6] [--dry-run] [--delete-flac]
                                [--workers 2] [--oggenc EXE]

Why Vorbis: DMC5's segments chain sample-exactly (exit cue -> entry cue). MP3 adds encoder padding that shifts every
stem; Opus isn't decodable by our plugin; Vorbis in Ogg carries the exact length (granule position) and has no
start offset, and the audio plugin decodes it from 1.2.0.

For each stem `audio/<seg>_<n>.flac` listed in `<music-dir>/<id>/manifest.json` (no ffmpeg: only dhw_oggenc.exe):
 1. `dhw_oggenc --decode` turns the FLAC into a WAV (FLAC's own MD5 is checked), `dhw_oggenc --quality Q` encodes the WAV
    to `audio/<seg>_<n>.ogg` (below-normal priority, at most 2 at a time), the WAV is deleted;
 2. **gapless check**: the Ogg's last page granule must equal the FLAC's frame count (libvorbis starts at sample 0 with
    no padding, so equal length = aligned). A stem that fails keeps its FLAC in the manifest (and the .ogg is deleted);
 3. the manifest's `file` entries (and the `loudness` cache keys) are switched to .ogg for verified stems; the original
    is kept once as `manifest.flac.json`;
 4. FLACs are deleted only with --delete-flac, and only for verified stems.
--dry-run: no writes; FLAC sizes now and an OGG estimate from the stems' durations (q6 ~ 192 kbit/s).

`start_lag_fast` (a cross-correlation of two decoded PCM streams, needs numpy) stays for the encoder's own test.
"""
import argparse
import concurrent.futures as cf
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:               # python -I does not put the script's folder on sys.path
    sys.path.insert(0, HERE)
import locate     # noqa: E402
import stemcheck  # noqa: E402

BELOW_NORMAL = 0x4000
RATE = 48000
# libvorbis nominal bitrates (kbit/s) by -q:a; the dry-run estimate scales the ratio measured on Devil Trigger
# (2026-12-09: q6 = 0.232 x the FLAC size; DMC5's stems are mostly 4-channel, so real rates are above nominal)
Q_KBPS = {0: 64, 1: 80, 2: 96, 3: 112, 4: 128, 5: 160, 6: 192, 7: 224, 8: 256, 9: 320, 10: 500}
RATIO_Q6 = 0.232


low_priority = stemcheck.low_priority


def start_lag_fast(a, b, ch):
    """Best lag (samples) of b against a around the first loud second, by FFT cross-correlation;
    0 = aligned. None if numpy is missing (then only the sample counts are checked). a, b: interleaved s16le bytes."""
    try:
        import numpy as np
    except ImportError:
        return None
    x = np.frombuffer(a, dtype=np.int16).reshape(-1, ch).mean(1)
    y = np.frombuffer(b, dtype=np.int16).reshape(-1, ch).mean(1)
    loud = np.nonzero(np.abs(x) > 1000)[0]
    if len(loud) == 0:
        return 0
    s = int(loud[0])
    n, maxlag = RATE, 2048
    lo, hi = max(0, s - maxlag), min(len(y), s + n + maxlag)
    ref = x[s:s + n]
    win = y[lo:hi]
    if len(ref) < 1024 or len(win) < len(ref):
        return 0
    m = 1 << (len(win) + len(ref)).bit_length()
    corr = np.fft.irfft(np.fft.rfft(win, m) * np.conj(np.fft.rfft(ref, m)), m)[:len(win) - len(ref) + 1]
    return int(np.argmax(corr)) + lo - s


def convert_one(oggenc, flac, quality, work):
    """FLAC -> WAV (scratch) -> Ogg next to it; verified by the last page's granule == the FLAC's frame count."""
    ogg = flac[:-5] + '.ogg'
    wav = os.path.join(work, os.path.basename(flac)[:-5] + '.wav')
    try:
        st = stemcheck.decode_flac(oggenc, flac, wav)
        stemcheck.encode(oggenc, wav, ogg, 'ogg', quality)
        n_flac = st['frames']
        if stemcheck.flac_frames(flac) != n_flac:
            raise stemcheck.StemError('FLAC header says %d frames, decoded %d' % (stemcheck.flac_frames(flac), n_flac))
        n_ogg = stemcheck.ogg_frames(ogg)
    except stemcheck.StemError as e:
        if os.path.isfile(ogg):
            os.remove(ogg)
        return dict(flac=flac, ok=False, why='convert failed: %s' % e)
    finally:
        if os.path.isfile(wav):
            os.remove(wav)
    ok = n_flac == n_ogg
    res = dict(flac=flac, ogg=ogg, ok=ok, samples_flac=n_flac, samples_ogg=n_ogg, lag=0, loud=[st['mean_db'], st['peak_db']],
               mb_flac=os.path.getsize(flac) / 1e6, mb_ogg=os.path.getsize(ogg) / 1e6)
    if not ok:
        res['why'] = 'length %d vs %d samples' % (n_flac, n_ogg)
        os.remove(ogg)
    return res


def stems_of(m):
    for n in m['nodes'].values():
        if n['type'] == 'segment':
            for s in n['stems']:
                if s.get('file'):
                    yield n, s


def remove_leftover_flacs(track_dir):
    """Delete the FLACs whose verified .ogg is the one in the manifest (an earlier run could not delete them: the game
    had them open). Returns (removed, still there). An unreadable manifest removes nothing."""
    removed = kept = 0
    try:
        with open(os.path.join(track_dir, 'manifest.json'), encoding='utf-8') as fh:
            files = [s['file'] for _, s in stems_of(json.load(fh))]
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return 0, 0
    for f in files:
        if not str(f).endswith('.ogg'):
            continue
        ogg = os.path.join(track_dir, f)
        flac = ogg[:-4] + '.flac'
        if not os.path.isfile(flac) or not os.path.isfile(ogg):
            continue
        try:
            if stemcheck.ogg_frames(ogg) != stemcheck.flac_frames(flac):
                kept += 1
                continue
            os.remove(flac)
            removed += 1
        except (OSError, stemcheck.StemError):
            kept += 1
    return removed, kept


def process(music, tid, a, oggenc):
    d = os.path.join(music, tid)
    mpath = os.path.join(d, 'manifest.json')
    with open(mpath, encoding='utf-8') as fh:
        m = json.load(fh)
    todo, flac_mb, est_mb = [], 0.0, 0.0
    for n, s in stems_of(m):
        f = s['file']
        if f.endswith('.ogg'):
            continue
        p = os.path.join(d, f)
        if not os.path.isfile(p):
            print('  missing %s' % f)
            continue
        flac_mb += os.path.getsize(p) / 1e6
        est_mb += os.path.getsize(p) / 1e6 * RATIO_Q6 * Q_KBPS.get(int(round(a.quality)), 192) / 192.0
        todo.append((s, p))
    if a.dry_run:
        print('%-30s %3d stems  FLAC %7.1f MB  -> OGG q%s ~%6.1f MB' % (tid, len(todo), flac_mb, a.quality, est_mb))
        return flac_mb, est_mb, 0, 0
    if a.delete_flac:
        gone, held = remove_leftover_flacs(d)
        if gone:
            print('%-30s removed %d FLAC file(s) already compressed earlier' % (tid, gone))
        if held:
            print('%-30s %d old FLAC file(s) still in use; they are removed on a later run' % (tid, held))
    if not todo:
        print('%-30s nothing to convert' % tid)
        return 0, 0, 0, 0
    work = tempfile.mkdtemp(prefix='dhw_compress_')
    try:
        with cf.ThreadPoolExecutor(max_workers=max(1, min(2, a.workers))) as ex:
            results = list(ex.map(lambda sp: convert_one(oggenc, sp[1], a.quality, work), todo))
    finally:
        shutil.rmtree(work, ignore_errors=True)
    backup = os.path.join(d, 'manifest.flac.json')
    if not os.path.isfile(backup):
        shutil.copyfile(mpath, backup)
    ok_mb, fails = 0.0, 0
    loudness = m.get('loudness')
    for (s, p), r in zip(todo, results):
        if r['ok']:
            old = s['file']
            s['file'] = old[:-5] + '.ogg'
            s['codec'] = 'vorbis q%s' % a.quality
            ok_mb += r['mb_ogg']
            if loudness is not None:        # normalize_music.py's cache is keyed by file; the PCM is the same
                loudness.pop(old, None)
                loudness[s['file']] = r['loud']
        else:
            fails += 1
            print('  KEPT FLAC %s: %s' % (os.path.basename(p), r.get('why')))
    m.setdefault('notes', []).append('stems converted to Ogg Vorbis q%s by compress_music.py (%d verified gapless, '
                                     '%d kept as FLAC)' % (a.quality, len(todo) - fails, fails))
    tmp = mpath + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(m, f, indent=1)
    os.replace(tmp, mpath)
    deleted = held = 0
    if a.delete_flac:
        for (s, p), r in zip(todo, results):
            if r['ok']:
                try:
                    os.remove(p)
                    deleted += 1
                except OSError:           # the game has it open: the manifest already points at the .ogg
                    held += 1
        if held:
            print('  %d FLAC file(s) are in use (is the game running?): kept for now, removed on a later run' % held)
    lags = sorted(set(r.get('lag') for r in results if r['ok']))
    print('%-30s %3d stems  FLAC %7.1f MB  -> OGG %6.1f MB (x%.2f)  gapless ok %d/%d (start lags %s)%s' % (
        tid, len(todo), flac_mb, ok_mb, ok_mb / flac_mb if flac_mb else 0, len(todo) - fails, len(todo), lags,
        ', FLACs deleted' if a.delete_flac else ''), flush=True)
    return flac_mb, ok_mb, len(todo) - fails, fails


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument('--theme', help='track id (folder name under the music dir)')
    g.add_argument('--all', action='store_true', help='every track folder with a manifest.json')
    ap.add_argument('--music-dir', help='default: the Wilds music folder')
    ap.add_argument('--quality', type=float, default=6, help='libvorbis quality (0..10), default 6 (~192 kbit/s)')
    ap.add_argument('--dry-run', action='store_true')
    ap.add_argument('--delete-flac', action='store_true', help='delete FLACs of verified stems')
    ap.add_argument('--workers', type=int, default=2, help='parallel encoder jobs (capped at 2)')
    ap.add_argument('--oggenc', help='dhw_oggenc.exe (default: bin next to the tool)')
    a = ap.parse_args(argv)
    if not a.music_dir:
        wilds = locate.find_wilds()
        if not wilds:
            ap.error('Monster Hunter Wilds not found: give --music-dir')
        a.music_dir = locate.music_dir(wilds)
    oggenc = a.oggenc or locate.find_oggenc()
    if not oggenc and not a.dry_run:
        ap.error('dhw_oggenc.exe not found (give --oggenc)')
    if oggenc and not os.path.isfile(oggenc):
        ap.error('dhw_oggenc.exe not found: %s' % oggenc)
    low_priority()
    if a.theme:
        tids = [a.theme]
    else:
        tids = sorted(t for t in os.listdir(a.music_dir) if os.path.isfile(os.path.join(a.music_dir, t, 'manifest.json')))
    tot = [0.0, 0.0, 0, 0]
    for t in tids:
        if not os.path.isfile(os.path.join(a.music_dir, t, 'manifest.json')):
            print('%s: no manifest.json in %s' % (t, a.music_dir))
            continue
        try:
            r = process(a.music_dir, t, a, oggenc)
        except (OSError, ValueError, KeyError, TypeError, AttributeError, stemcheck.StemError) as e:
            print('%s: not converted (%s: %s)' % (t, type(e).__name__, e))
            r = (0, 0, 0, 1)
        tot = [x + y for x, y in zip(tot, r)]
    if len(tids) > 1 or a.dry_run:
        print('TOTAL FLAC %.0f MB -> OGG %s%.0f MB%s' % (tot[0], '~' if a.dry_run else '', tot[1],
              '' if a.dry_run else ' (gapless ok %d, kept FLAC %d)' % (tot[2], tot[3])))
    return 1 if tot[3] else 0


if __name__ == '__main__':
    sys.exit(main())
