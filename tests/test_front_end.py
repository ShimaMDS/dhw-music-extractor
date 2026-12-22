"""Tests for extractor\\dhw_music.py with a fake backend and fake input. Prints `ok`; exits non-zero on failure."""
import json
import os
import sys
import tempfile
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'extractor'))
import dhw_music as dm  # noqa: E402
import locate  # noqa: E402


def touch(path, data=b''):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'wb') as f:
        f.write(data)


class FakeBackend:
    instances = []

    def __init__(self, dmc5, out, fmt, vgm, enc, force):
        self.out, self.a = out, types.SimpleNamespace(format=fmt)
        self.extracted, self.compressed = [], []
        FakeBackend.instances.append(self)

    def paks_read(self):
        return ['re_chunk_000.pak']

    def tracks(self):
        gone = getattr(FakeBackend, 'no_ingame', False)
        no_vm = getattr(FakeBackend, 'no_vm', False)
        rows = [dict(id='nero', title='Devil Trigger', who='', bank='bgm_ingame', present=not gone, est_flac_mb=100.0),
                dict(id='dante', title='Subhuman', who='', bank='bgm_ingame', present=not gone, est_flac_mb=100.0),
                dict(id='silver_bullet', title='Silver Bullet', who='', bank='bgm_m20_boss', present=gone,
                     est_flac_mb=100.0),
                dict(id='dmc1_public_enemy', title='Public Enemy', who='', bank='bgm_dlc_set_01', present=False,
                     est_flac_mb=43.0)]
        if no_vm:
            rows.append(dict(id='vm', title='Bury the Light (rank-driven)', who='', bank='bgm_ingame', present=False,
                             reason='no_event', est_flac_mb=43.0))
        return rows

    def resolve(self, n):
        n = {'devil_trigger': 'nero'}.get(n, n)
        return n if n in ('nero', 'dante', 'dmc1_public_enemy', 'vm') else None

    def is_complete(self, tid):
        return os.path.isfile(os.path.join(self.out, tid, 'manifest.json'))

    def warnings(self):
        w, FakeBackend.pending = getattr(FakeBackend, 'pending', []), []
        return w

    def needs_redo(self, tid):
        return tid in getattr(FakeBackend, 'redo', ()) and self.is_complete(tid)

    def remove_leftover_flacs(self, tids):
        return getattr(FakeBackend, 'leftovers', (0, 0))

    def extract(self, tid):
        if tid == 'dante' and getattr(FakeBackend, 'fail_dante', False):
            raise RuntimeError('boom')
        self.extracted.append((tid, self.a.format))
        ext = 'ogg' if self.a.format == 'ogg' else 'flac'
        write_track(os.path.join(self.out, tid), ext)
        if tid in getattr(FakeBackend, 'redo', ()):
            FakeBackend.redo = [t for t in FakeBackend.redo if t != tid]

    def compress(self, tids):
        self.compressed += tids
        return []

    def close(self):
        pass


def write_track(folder, ext):
    manifest = {'nodes': {'1': {'type': 'segment', 'stems': [{'file': 'audio/a.' + ext}]}}}
    touch(os.path.join(folder, 'manifest.json'), json.dumps(manifest).encode())
    touch(os.path.join(folder, 'audio', 'a.' + ext), b'x' * 1000)


class FakeLoc:
    """locate with everything canned."""
    DMC5_MARKER = locate.DMC5_MARKER
    TOOL_ROOT = locate.TOOL_ROOT
    resolve_dmc5_input = staticmethod(locate.resolve_dmc5_input)
    check_output = staticmethod(locate.check_output)
    music_dir = staticmethod(locate.music_dir)

    def __init__(self, dmc5, wilds, found=True):
        self.d, self.w, self.found = dmc5, wilds, found

    def find_dmc5(self, reg=None):
        return self.d if self.found else None

    def find_wilds(self, start=None, reg=None):
        return self.w

    def find_vgmstream(self, root=None):
        return 'vgm'

    def find_oggenc(self, root=None):
        return 'enc'


def drive(argv, inputs, loc, backend=FakeBackend):
    lines, it = [], iter(inputs)

    def inp(prompt=''):
        lines.append('> ' + prompt)
        try:
            return next(it)
        except StopIteration:
            raise EOFError

    env = dm.Env(input_fn=inp, print_fn=lambda *a: lines.append(' '.join(str(x) for x in a)), backend_factory=backend,
                 loc=loc)
    code = dm.main(argv, env)
    return code, '\n'.join(lines)


def main():
    with tempfile.TemporaryDirectory() as tmp:
        dmc5 = os.path.join(tmp, 'dmc5')
        touch(os.path.join(dmc5, 're_chunk_000.pak'))
        wilds = os.path.join(tmp, 'wilds')
        out = os.path.join(wilds, 'reframework', 'data', 'DevilHunterWilds', 'music')
        loc = FakeLoc(dmc5, wilds)

        # 1. interactive, default answers: Compressed, extract all present
        FakeBackend.instances.clear()
        code, text = drive([], ['', '', ''], loc)
        b = FakeBackend.instances[0]
        assert code == 0, text
        assert b.extracted == [('nero', 'ogg'), ('dante', 'ogg')], b.extracted
        assert 'needs DLC: Battle Tracks pack 1 (Devil May Cry 1)' in text, text
        assert 'Choose 1 or 2 [1]:' in text and 'Extract 2 tracks' in text and 'Press Enter to close' in text, text
        assert 'about 49 MB' in text and 'about 200 MB' in text, text      # 200 MB FLAC * 0.244 = 49 MB

        # 2. second run: everything already extracted (Compressed), no format question
        FakeBackend.instances.clear()
        code, text = drive(['--no-pause'], [], loc)
        assert code == 0 and FakeBackend.instances[0].extracted == [], text
        assert 'already extracted (Compressed)' in text and 'Choose 1' not in text, text

        # 3. Original quality via menu choice 2 after wiping; then a later run offers compressing the FLACs
        import shutil
        shutil.rmtree(out)
        FakeBackend.instances.clear()
        code, text = drive([], ['2', 'y', ''], loc)
        assert FakeBackend.instances[0].extracted == [('nero', 'flac'), ('dante', 'flac')], text
        assert 'Compress the' not in text           # not offered in the run that just chose FLAC
        FakeBackend.instances.clear()
        code, text = drive([], ['y', ''], loc)       # y = compress; then Enter
        b = FakeBackend.instances[0]
        assert b.compressed == ['nero', 'dante'] and 'Compress the 2 tracks saved as Original quality' in text, text
        # answering the default (no) leaves them
        FakeBackend.instances.clear()
        code, text = drive([], ['', ''], loc)
        assert FakeBackend.instances[0].compressed == [], text

        # 4. non-interactive flags
        shutil.rmtree(out)
        FakeBackend.instances.clear()
        code, text = drive(['--yes', '--theme', 'devil_trigger', '--format', 'original'], [], loc)
        assert code == 0 and FakeBackend.instances[0].extracted == [('nero', 'flac')], text
        assert 'Press Enter' not in text
        FakeBackend.instances.clear()
        code, text = drive(['--yes', '--all-battle', '--compress-original'], [], loc)
        b = FakeBackend.instances[0]
        assert b.extracted == [('dante', 'ogg')] and b.compressed == ['nero'], (b.extracted, b.compressed)
        code, text = drive(['--yes', '--theme', 'dmc1_public_enemy'], [], loc)
        assert code == 1 and 'needs DLC' in text, text
        code, text = drive(['--yes', '--theme', 'nope'], [], loc)
        assert code == 1 and 'Unknown track' in text, text
        code, text = drive(['--list', '--no-pause'], [], loc)
        assert code == 0 and 'Subhuman' in text, text

        # 5. one track fails: the others still finish, exit code 1, named in plain words
        shutil.rmtree(out)
        FakeBackend.fail_dante = True
        code, text = drive(['--yes'], [], loc)
        FakeBackend.fail_dante = False
        assert code == 1 and 'FAILED: boom' in text and 'did not finish: Subhuman' in text, text
        assert os.path.isfile(os.path.join(out, 'nero', 'manifest.json'))

        # 6. declining the question extracts nothing
        shutil.rmtree(out)
        FakeBackend.instances.clear()
        code, text = drive([], ['1', 'n', ''], loc)
        assert FakeBackend.instances[0].extracted == [] and 'Nothing extracted' in text, text

        # 7. DMC5 not found: asked for the folder (quoted drag-and-drop), then proceeds
        shutil.rmtree(out, ignore_errors=True)
        FakeBackend.instances.clear()
        code, text = drive(['--yes'], ['"%s"' % dmc5], FakeLoc(None, wilds, found=False))
        assert code == 0 and 'Could not find Devil May Cry 5' in text and dmc5 in text, text
        # ... and gives up with a plain message when nothing usable is entered
        code, text = drive(['--yes'], ['', ''], FakeLoc(None, wilds, found=False))
        assert code == 1 and 'was not found' in text, text

        # 8. output inside DMC5 refused
        code, text = drive(['--yes', '--out', os.path.join(dmc5, 'music')], [], loc)
        assert code == 1 and 'inside the DMC5 folder' in text, text

        # 9. Wilds missing and no --out
        code, text = drive(['--yes'], [], FakeLoc(dmc5, None))
        assert code == 1 and 'Monster Hunter Wilds was not found' in text, text

        # 10. the battle music bank is gone: named, no "All done", exit code 1, pak list and log file, neutral wording
        shutil.rmtree(out, ignore_errors=True)
        FakeBackend.no_ingame = True
        FakeBackend.instances.clear()
        code, text = drive(['--yes'], [], loc)
        FakeBackend.no_ingame = False
        assert code == 1 and 'All done' not in text, text
        assert 'NOT EXTRACTED: Devil Trigger, Subhuman' in text, text
        assert "files are incomplete, or a DMC5 music mod may" in text and 'Verify integrity' in text, text
        assert 'remove the mod' in text and 'patch_005' not in text, text
        assert 'DMC5 files read: re_chunk_000.pak' in text, text
        assert 'needs the DMC5 game files' in text and 'needs DLC: the base game' not in text, text
        assert FakeBackend.instances[0].extracted == [('silver_bullet', 'ogg')], text
        logfile = os.path.join(out, 'extract-log.txt')
        assert os.path.join(out, 'extract-log.txt') in text, text
        with open(logfile, encoding='utf-8') as f:
            assert 'NOT EXTRACTED: Devil Trigger, Subhuman' in f.read()
        # a normal run still says All done and also names the log
        shutil.rmtree(out)
        code, text = drive(['--yes'], [], loc)
        assert code == 0 and 'All done' in text and 'NOT EXTRACTED' not in text and 'extract-log.txt' in text, text

        # 11. only the update's theme missing (no patch_005): the update hint, and --theme X still returns 0
        shutil.rmtree(out)
        FakeBackend.no_vm = True
        code, text = drive(['--yes'], [], loc)
        assert code == 1 and 'NOT EXTRACTED: Bury the Light (rank-driven)' in text, text
        assert 're_chunk_000.pak.patch_005.pak), which is missing' in text and 'music mod' not in text, text
        assert "needs DMC5's latest update file" in text, text
        code, text = drive(['--yes', '--theme', 'nero', '--force'], [], loc)
        assert code == 0 and 'All done' in text and 'NOT EXTRACTED' not in text, text
        code, text = drive(['--yes', '--theme', 'vm'], [], loc)
        assert code == 1 and 'Problem:' in text and 'which is missing' in text, text
        FakeBackend.no_vm = False

        # 12. a track from the old renderer is offered again; unattended, it keeps its format
        shutil.rmtree(out)
        drive(['--yes', '--format', 'flac'], [], loc)
        FakeBackend.redo = ['dante']
        FakeBackend.instances.clear()
        code, text = drive(['--yes'], [], loc)
        assert dm.REDO_TEXT in text, text
        assert FakeBackend.instances[0].extracted == [('dante', 'flac')], FakeBackend.instances[0].extracted
        FakeBackend.redo = ['dante']
        FakeBackend.instances.clear()
        code, text = drive([], ['1', 'y', '', ''], loc)
        assert FakeBackend.instances[0].extracted == [('dante', 'ogg')], text
        FakeBackend.redo = ['dante']
        FakeBackend.instances.clear()
        code, text = drive([], ['1', 'n', ''], loc)
        assert FakeBackend.instances[0].extracted == [] and 'Nothing extracted' in text, text
        FakeBackend.redo = []

        # 13. existing_format comes from the manifest, not from what lies in the folder
        write_track(os.path.join(out, 'nero'), 'ogg')
        touch(os.path.join(out, 'nero', 'audio', 'a.flac'), b'x')
        assert dm.existing_format(out, 'nero') == 'ogg'
        touch(os.path.join(out, 'nero', 'manifest.json'), b'{"nodes"')
        assert dm.existing_format(out, 'nero') is None

        # 14. warnings and removed leftovers are printed; an unexpected error leaves its traceback in the log
        FakeBackend.pending, FakeBackend.leftovers = ['skipped x.pak: cut off'], (2, 1)
        code, text = drive(['--yes'], [], loc)
        FakeBackend.leftovers = (0, 0)
        assert 'Warning: skipped x.pak: cut off' in text and 'Removed 2 old FLAC' in text, text
        assert '1 old FLAC file(s) are still in use' in text, text

        def broken(*args):
            raise ValueError('kaboom')
        shutil.rmtree(out)
        code, text = drive(['--yes'], [], loc, backend=broken)
        assert code == 1 and 'Something went wrong: kaboom' in text, text
        assert os.path.join(out, 'extract-log.txt') in text and 'Traceback' not in text, text
        with open(os.path.join(out, 'extract-log.txt'), encoding='utf-8') as f:
            log = f.read()
        assert 'Traceback' in log and 'ValueError: kaboom' in log, log

        # 15. started by the .bat (DHW_BAT): python does not pause a second time
        os.environ['DHW_BAT'] = '1'
        code, text = drive([], ['', '', ''], loc)
        del os.environ['DHW_BAT']
        assert 'Press Enter to close' not in text, text

        # 16. a pak error leaves no temporary folder behind
        tempfile.tempdir = os.path.join(tmp, 'scratch')
        os.makedirs(tempfile.tempdir)
        try:
            empty = os.path.join(tmp, 'emptydmc5')
            os.makedirs(empty)
            try:
                dm.Backend(empty, out, 'ogg', 'vgm', 'enc')
            except RuntimeError as e:
                assert 'no DMC5 paks' in str(e), e
            else:
                raise AssertionError('no error for a folder without paks')
            assert os.listdir(tempfile.tempdir) == [], os.listdir(tempfile.tempdir)
        finally:
            tempfile.tempdir = None
    print('ok')


if __name__ == '__main__':
    try:
        main()
    except AssertionError as e:
        print('FAIL', e)
        sys.exit(1)
