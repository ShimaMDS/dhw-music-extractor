"""Measure every extracted DMC5 battle track and store a makeup gain in its manifest ("mix_gain_db"), which music.lua
adds to every stem.

Why: the stems come out of DMC5's Wwise banks at the level they had before DMC5's own bus gains (Init.bnk, not read),
so they are ~10 dB quieter than finished music (Nero's low-rank layer averages -33 dB, peaks -14.7 dB). In a Wilds fight
that was "faint or not audible at all" (the user, 2026-12-09, Rey Dau).

Rule per track: gain = min(TARGET_MEAN - the track's duration-weighted mean, PEAK_CEIL - loudest stem's peak), never
below 0. The weighted mean is the power average of every stem weighted by its segment's length, so one short loud
stinger can't set the gain (first version used the loudest stem: Dante got +1.8 dB from a 10 s stinger while its
loops sat at -24 dB). No single stem peaks above PEAK_CEIL at volume 100. Uses ffmpeg volumedetect
(mean = RMS over the file, peak = sample peak), one file at a time at idle priority (the game may be running).
Results are cached in the manifest ("loudness": {file: [mean_db, peak_db]}): reruns only measure new files.

Usage: python -I normalize_music.py [music folder] [--ffmpeg PATH] [--force] [--dry-run]
"""
import argparse
import json
import math
import os
import re
import shutil
import subprocess
import sys

# -24 (2026-12-09, after a V hunt: "about 25% louder and it will be fine"): V had been heard at ~-28.4 dB weighted
# (the plugin capped each stem at 1.0, eating most of the makeup; music.lua now stages the gain on the music group),
# so -24 here puts V ~2 dB above that, and every track at the same loudness; the x2 output gain comes on top.
# PEAK_CEIL: plugin 1.2.1's output limiter catches peaks, so the cap only stops absurd gains.
TARGET_MEAN = -24.0
PEAK_CEIL = 12.0
IDLE = 0x00000040  # IDLE_PRIORITY_CLASS

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:               # python -I does not put the script's folder on sys.path
    sys.path.insert(0, HERE)
import locate  # noqa: E402


def default_music():
    wilds = locate.find_wilds()
    return locate.music_dir(wilds) if wilds else None


def measure(ffmpeg, path):
    """ffmpeg volumedetect. Only for stems whose loudness the extractor didn't cache (dhw_oggenc measures it while
    encoding, so a normal run never gets here)."""
    if not ffmpeg:
        raise RuntimeError('no cached loudness for %s and no ffmpeg to measure it (extract the track again)' % path)
    flags = IDLE if sys.platform == 'win32' else 0
    p = subprocess.run([ffmpeg, '-hide_banner', '-nostats', '-i', path, '-af', 'volumedetect', '-f', 'null', '-'],
                       capture_output=True, text=True, creationflags=flags)
    mean = re.search(r'mean_volume:\s*(-?[\d.]+|-inf) dB', p.stderr)
    peak = re.search(r'max_volume:\s*(-?[\d.]+|-inf) dB', p.stderr)
    if not mean or not peak:
        raise RuntimeError('volumedetect failed for %s: %s' % (path, p.stderr[-300:]))
    f = lambda s: -200.0 if s == '-inf' else float(s)
    return f(mean.group(1)), f(peak.group(1))


def stem_files(m):
    """{file: segment length in s} for every stem in the manifest"""
    files = {}
    for n in (m.get('nodes') or {}).values():
        for st in n.get('stems') or []:
            if st.get('file'):
                files[st['file']] = max(files.get(st['file'], 0.0), (n.get('duration_ms') or 0) / 1000.0)
    return files


def weighted_mean(loud, dur):
    tot = pw = 0.0
    for f, (mean, _) in loud.items():
        w = dur.get(f) or 1.0
        if mean > -150:
            pw += 10 ** (mean / 10) * w
            tot += w
    return 10 * math.log10(pw / tot) if tot > 0 and pw > 0 else -200.0


def track_gain(loud, dur):
    peaks = [v[1] for v in loud.values() if v[1] > -150]
    wm = weighted_mean(loud, dur)
    if not peaks or wm < -150:
        return 0.0, wm
    g = min(TARGET_MEAN - wm, PEAK_CEIL - max(peaks))
    return round(max(0.0, g), 1), wm


def set_gain(m, name, loud=None):
    """Put mix_gain_db into the manifest dict from the stems' loudness (`m['loudness']` unless given). Returns it."""
    files = stem_files(m)
    loud = dict(m.get('loudness') or {}) if loud is None else loud
    loud = {f: loud[f] for f in files if f in loud}
    g, wm = track_gain(loud, files)
    lp = max((v[1] for v in loud.values()), default=-200)
    print('%-30s %3d stems  weighted mean %6.1f  peak %6.1f  -> gain %+5.1f dB (mean after %6.1f)' % (
        name, len(loud), wm, lp, g, wm + g))
    m['loudness'] = loud
    m['mix_gain_db'] = g
    m['mix_gain_rule'] = 'min(%.1f - duration-weighted mean, %.1f - loudest peak), >= 0 (normalize_music.py)' % (
        TARGET_MEAN, PEAK_CEIL)
    return g


def process(track_dir, ffmpeg, force, dry):
    mp = os.path.join(track_dir, 'manifest.json')
    with open(mp, encoding='utf-8') as fh:
        m = json.load(fh)
    loud = {} if force else dict(m.get('loudness') or {})
    for f in stem_files(m):
        if f in loud:
            continue
        path = os.path.join(track_dir, f)
        if not os.path.isfile(path):
            print('  missing %s' % f)
            continue
        loud[f] = list(measure(ffmpeg, path))
    g = set_gain(m, os.path.basename(track_dir), loud)
    if dry:
        return g
    tmp = mp + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as fh:
        json.dump(m, fh, indent=1)
    os.replace(tmp, mp)
    return g


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('music', nargs='?', default=default_music())
    ap.add_argument('--ffmpeg', default=shutil.which('ffmpeg'), help='dev only: measures stems with no cached loudness')
    ap.add_argument('--force', action='store_true', help='measure again even if cached (needs ffmpeg)')
    ap.add_argument('--dry-run', action='store_true', help='print, do not write manifests')
    a = ap.parse_args()
    if not a.music:
        ap.error('music folder not found: give it as an argument')
    for name in sorted(os.listdir(a.music)):
        d = os.path.join(a.music, name)
        if os.path.isfile(os.path.join(d, 'manifest.json')):
            process(d, a.ffmpeg, a.force, a.dry_run)


if __name__ == '__main__':
    main()
