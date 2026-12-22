"""Small helpers shared by the extractor and the compressor: run dhw_oggenc.exe and check what it wrote, without ffmpeg.

    encode(oggenc, wav, out, fmt, quality)   -> the stats dict dhw_oggenc prints (frames, channels, rate, mean_db, peak_db)
    decode_flac(oggenc, flac, wav)           -> same dict, for `dhw_oggenc --decode`
    ogg_frames(path)                         -> the last Ogg page's granule position (= the stream's exact frame count)
    flac_frames(path)                        -> total_samples from the FLAC STREAMINFO
    check_stem(path, fmt, frames)            -> raises StemError unless the file holds exactly `frames` frames
"""
import json
import os
import struct
import subprocess

BELOW_NORMAL = 0x4000


class StemError(Exception):
    pass


def low_priority():
    """Run this process below normal priority (the game may be running). True if Windows accepted it."""
    if os.name != 'nt':
        return False
    import ctypes
    from ctypes import wintypes
    k = ctypes.WinDLL('kernel32', use_last_error=True)
    k.GetCurrentProcess.restype = wintypes.HANDLE     # the default (int) truncates the handle: the call then fails
    k.GetCurrentProcess.argtypes = []
    k.SetPriorityClass.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    k.SetPriorityClass.restype = wintypes.BOOL
    return bool(k.SetPriorityClass(k.GetCurrentProcess(), BELOW_NORMAL))


def _run(cmd):
    flags = BELOW_NORMAL if os.name == 'nt' else 0
    r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=flags)
    if r.returncode != 0:
        raise StemError('%s failed: %s' % (os.path.basename(cmd[0]), r.stderr.decode(errors='replace').strip()[-400:]))
    try:
        return json.loads(r.stdout.decode().strip().splitlines()[-1])
    except (ValueError, IndexError):
        raise StemError('%s printed no statistics' % os.path.basename(cmd[0]))


def encode(oggenc, wav, out, fmt, quality=6.0):
    """WAV -> Ogg Vorbis (fmt 'ogg') or FLAC (fmt 'flac')."""
    cmd = [oggenc] + (['--flac'] if fmt == 'flac' else ['--quality', str(quality)]) + [wav, out]
    return _run(cmd)


def decode_flac(oggenc, flac, wav):
    return _run([oggenc, '--decode', flac, wav])


def ogg_frames(path):
    """Granule position of the last Ogg page (walks the pages, so bytes inside a page can't be mistaken for one)."""
    with open(path, 'rb') as f:
        data = f.read()
    p, last = 0, None
    while p + 27 <= len(data):
        if data[p:p + 4] != b'OggS':
            raise StemError('%s: damaged Ogg stream (page header expected at byte %d)' % (os.path.basename(path), p))
        granule = struct.unpack_from('<q', data, p + 6)[0]
        nseg = data[p + 26]
        if p + 27 + nseg > len(data):
            raise StemError('%s: Ogg stream is cut off' % os.path.basename(path))
        body = sum(data[p + 27:p + 27 + nseg])
        p += 27 + nseg + body
        if p > len(data):
            raise StemError('%s: Ogg stream is cut off' % os.path.basename(path))
        if granule >= 0:
            last = granule
    if last is None:
        raise StemError('%s: no audio pages' % os.path.basename(path))
    return last


def flac_frames(path):
    with open(path, 'rb') as f:
        head = f.read(42)
    if len(head) < 42 or head[:4] != b'fLaC' or (head[4] & 0x7F) != 0:
        raise StemError('%s: not a FLAC file' % os.path.basename(path))
    return int.from_bytes(head[8 + 10:8 + 18], 'big') & ((1 << 36) - 1)


def check_stem(path, fmt, frames):
    got = ogg_frames(path) if fmt == 'ogg' else flac_frames(path)
    if got != frames:
        raise StemError('%s: %d frames, expected %d' % (os.path.basename(path), got, frames))
    return got
