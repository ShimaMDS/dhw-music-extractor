"""DHW Music Extractor: the friendly front end.

Finds DMC5 and Monster Hunter Wilds, lists which battle tracks your DMC5 has, asks how to save them and extracts them
for the mod Devil Hunter - Wilds. Reads DMC5, never writes there. Run through `Extract DMC5 Music.bat`
(`python\\python.exe -I extractor\\dhw_music.py`), or with flags:

    --list                 show the tracks and exit
    --all-battle           extract every track present (default when nothing else is given)
    --theme ID             extract one track (repeatable)
    --dmc5 DIR  --out DIR  folders (default: found automatically)
    --format ogg|flac|compressed|original
    --compress-original    also convert tracks saved earlier as Original quality (FLAC) to Compressed (Ogg)
    --force                redo finished tracks
    --yes                  no questions (format defaults to Compressed)
    --no-pause             don't wait for Enter at the end

What `extract_dmc5_music.py` must offer (the adapter `Backend` below is the only code that touches it):
    THEMES, ALIASES, Session(a, work) with .why_absent(info) .discover_extra() .build(tid, info) .extract(tid, info)
    .warnings, describe(m) -> {'est_mb': FLAC MB, ...}, is_complete(out, tid), needs_redo(out, tid), low_priority(),
    where `a` has: dmc5, out, format ('ogg' | 'flac'), quality, structure_only, keep_work, vgmstream, oggenc.
    Session.extract(tid, info) writes the stems in a.format itself, with the manifest's loudness gain.
And `compress_music` must offer `main(argv)` (with `--oggenc EXE`, no ffmpeg) and remove_leftover_flacs(track_dir).
"""
import argparse
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import traceback
import types

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:               # python -I does not add the script folder for imported modules
    sys.path.insert(0, HERE)

import locate  # noqa: E402

VERSION = '0.1.2'
OGG_RATIO = 0.244          # Ogg q6 size / FLAC size (all 21 tracks: about 970 MB as FLAC)
FALLBACK_FLAC_MB = 43.0    # per track, when a size can't be estimated
FORMAT_WORDS = {'ogg': 'ogg', 'compressed': 'ogg', 'flac': 'flac', 'original': 'flac'}

PACKS = {'bgm_dlc_set_01': 'Battle Tracks pack 1 (Devil May Cry 1)',
         'bgm_dlc_set_02': 'Battle Tracks pack 2 (Devil May Cry 2)',
         'bgm_dlc_set_03': 'Battle Tracks pack 3 (Devil May Cry 3)',
         'bgm_dlc_set_04': 'Battle Tracks pack 4 (Devil May Cry 4)'}

# Banks that are not DLC packs: the DMC5 file that has them. The Special Edition tracks' bank is in the update, not in a
# DLC folder.
PATCH_FILE = 're_chunk_000.pak.patch_005.pak'
UPDATES = {'bgm_ingame': 'the DMC5 game files (re_chunk_000.pak)',
           'bgm_m20_boss': 'the DMC5 game files (re_chunk_000.pak)',
           'bgm_dlc_set_05_bst': "DMC5's latest update file (%s)" % PATCH_FILE}

# The character themes. Missing ones get a clear message at the end. nero / dante / v are in the base pak;
# vm (the rank-driven Bury the Light) and vergil need the latest update.
CHARACTER_IDS = ('nero', 'dante', 'v', 'vm', 'vergil')
UPDATE_IDS = ('vm', 'vergil')
LOG_NAME = 'extract-log.txt'
REDO_TEXT = 'extracted by an older version with a crossfade fault: extract again'


def need_text(bank, reason='no_bank', tid=None):
    """Why a track is not available: a missing DLC pack, a missing DMC5 file, or a damaged one."""
    if reason == 'unreadable':
        return 'could not be read (damaged file: verify the DMC5 files in Steam)'
    if reason == 'no_event':
        if tid in UPDATE_IDS:
            return "needs DMC5's latest update file (%s), which is missing" % PATCH_FILE
        return "is not in this DMC5's %s bank (DMC5's files are incomplete, or a music mod replaced them)" % bank
    if bank in UPDATES:
        return 'needs ' + UPDATES[bank]
    return 'needs DLC: ' + PACKS.get(bank, bank)


def missing_help(rows):
    """(titles, help lines) for the character themes that are not available."""
    gone = [r for r in rows if r['id'] in CHARACTER_IDS and not r['present']]
    lines = []

    def update_only(r):            # the bank is there, or the track has its bank in the update itself
        return r['id'] == 'vergil' or (r['id'] == 'vm' and r.get('reason') == 'no_event')
    if any(not update_only(r) for r in gone):
        lines += ["DMC5's battle music was not found complete: DMC5's files are incomplete, or a DMC5 music mod may",
                  'have replaced them. In Steam: Devil May Cry 5 > Properties > Installed Files > "Verify integrity of',
                  'game files" (or remove the mod), then run this tool again.']
    if any(update_only(r) for r in gone):
        lines += ["Bury the Light comes from DMC5's latest update file (%s), which is missing." % PATCH_FILE,
                  'In Steam: Devil May Cry 5 > Properties > Installed Files > "Verify integrity of game files".',
                  'Wait for it to finish, then run this tool again.']
    return [r['title'] for r in gone], lines


# ------------------------------------------------------------------------------------------------ backend

class Backend:
    """The only code that talks to extract_dmc5_music.py / compress_music.py (see the module docstring)."""

    def __init__(self, dmc5, out, fmt, vgmstream, oggenc, force=False):
        self.emx = _load('extract_dmc5_music')
        self.out = out
        self.a = types.SimpleNamespace(dmc5=dmc5, out=out, format=fmt, quality=6.0, structure_only=False,
                                       keep_work=False, vgmstream=vgmstream, oggenc=oggenc, force=force,
                                       ffmpeg=None, wwiser=None)
        self.emx.low_priority()
        self.work = tempfile.mkdtemp(prefix='dhw_music_')
        try:
            self.session = self.emx.Session(self.a, self.work)
        except BaseException:
            self.close()           # no empty temporary folder left behind by a pak error
            raise
        self._themes = None
        self._warned = 0

    def themes(self):
        if self._themes is None:
            t = dict(self.emx.THEMES)
            t.update(self.session.discover_extra())
            self._themes = t
        return self._themes

    def tracks(self):
        """[{id, title, who, bank, present, reason, est_flac_mb}] in catalogue order; jukebox 17 (never in DMC5) is left
        out."""
        rows = []
        for tid, info in self.themes().items():
            if not info.get('bank'):
                continue
            reason = self.session.why_absent(info)
            est = FALLBACK_FLAC_MB
            if reason is None:
                try:
                    _, _, m = self.session.build(tid, info)
                except Exception as e:
                    reason = 'unreadable'
                    self.session.warnings.append('skipped %s: %s: %s' % (info['title'], type(e).__name__, e))
                else:
                    try:
                        est = float(self.emx.describe(m)['est_mb'])
                    except Exception:
                        pass
            rows.append(dict(id=tid, title=info['title'], who=info.get('who', ''), bank=info['bank'],
                             present=reason is None, reason=reason, est_flac_mb=est))
        return rows

    def warnings(self):
        """Warnings not handed out yet (skipped paks, banks, tracks)."""
        new = self.session.warnings[self._warned:]
        self._warned = len(self.session.warnings)
        return new

    def paks_read(self):
        """Names of the DMC5 pak files that were read (relative to the DMC5 folder)."""
        return list(getattr(self.session.ps, 'files_read', []))

    def resolve(self, name):
        tid = self.emx.ALIASES.get(name, name)
        return tid if tid in self.themes() else None

    def extract(self, tid):
        self.session.extract(tid, self.themes()[tid])

    def is_complete(self, tid):
        return self.emx.is_complete(self.out, tid)

    def needs_redo(self, tid):
        return self.emx.needs_redo(self.out, tid)

    def remove_leftover_flacs(self, tids):
        """Delete FLACs an earlier compression could not (the game had them open). Returns (removed, still there)."""
        cm = _load('compress_music')
        total = [0, 0]
        for tid in tids:
            total = [x + y for x, y in zip(total, cm.remove_leftover_flacs(os.path.join(self.out, tid)))]
        return tuple(total)

    def compress(self, tids):
        """Convert finished FLAC tracks to Ogg (verified stems only, FLACs deleted). Returns the failed track ids."""
        cm = _load('compress_music')
        bad = []
        for tid in tids:
            args = ['--theme', tid, '--music-dir', self.out, '--quality', '6', '--delete-flac']
            if self.a.oggenc:
                args += ['--oggenc', self.a.oggenc]
            if cm.main(args) != 0:
                bad.append(tid)
        return bad

    def close(self):
        shutil.rmtree(self.work, ignore_errors=True)


def _load(name):
    path = os.path.join(HERE, name + '.py')
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


# ------------------------------------------------------------------------------------------------ helpers

def existing_format(out, tid):
    """'flac' / 'ogg': the format the track's manifest names (a FLAC that could not be deleted doesn't count); None if
    there is no readable manifest."""
    try:
        with open(os.path.join(out, tid, 'manifest.json'), encoding='utf-8') as f:
            m = json.load(f)
        ext = {os.path.splitext(s['file'])[1].lower() for n in m['nodes'].values() if n['type'] == 'segment'
               for s in n['stems'] if s.get('file')}
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return None
    if '.flac' in ext:
        return 'flac'
    return 'ogg' if '.ogg' in ext else None


def folder_mb(path):
    total = 0
    for root, _, files in os.walk(path):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return total / 1e6


def fmt_mb(mb):
    return '%.1f GB' % (mb / 1000) if mb >= 1000 else '%.0f MB' % mb


def parse_args(argv):
    ap = argparse.ArgumentParser(prog='dhw_music', description='Extract DMC5 battle music for Devil Hunter - Wilds.')
    ap.add_argument('--list', action='store_true')
    ap.add_argument('--all-battle', action='store_true')
    ap.add_argument('--theme', action='append', default=[])
    ap.add_argument('--dmc5')
    ap.add_argument('--out')
    ap.add_argument('--format', choices=sorted(FORMAT_WORDS))
    ap.add_argument('--compress-original', action='store_true')
    ap.add_argument('--force', action='store_true')
    ap.add_argument('--yes', '-y', action='store_true')
    ap.add_argument('--no-pause', action='store_true')
    return ap.parse_args(argv)


class Env:
    """Everything the front end touches outside itself; tests replace these."""

    def __init__(self, input_fn=input, print_fn=print, backend_factory=Backend, loc=locate, reg=None, root=None):
        self.input, self.print, self.backend_factory = input_fn, print_fn, backend_factory
        self.loc, self.reg, self.root = loc, reg, root


def ask(env, prompt, default=''):
    try:
        t = env.input(prompt).strip()
    except EOFError:
        t = ''
    return t or default


def ask_yes(env, prompt, default_yes):
    t = ask(env, prompt + (' [Y/n] ' if default_yes else ' [y/N] ')).lower()
    return default_yes if not t else t.startswith('y')


# ------------------------------------------------------------------------------------------------ the flow

def find_dmc5(env, given):
    p = env.print
    if given:
        d = env.loc.resolve_dmc5_input(given)
        if not d:
            raise UserError('The DMC5 folder "%s" does not contain %s.' % (given, env.loc.DMC5_MARKER))
        return d
    d = env.loc.find_dmc5(env.reg)
    if d:
        return d
    p('Could not find Devil May Cry 5 in your Steam libraries.')
    for _ in range(3):
        p('Drag the Devil May Cry 5 folder (the one holding %s) into this window and press Enter,' % env.loc.DMC5_MARKER)
        t = ask(env, 'or just press Enter to quit: ')
        if not t:
            break
        d = env.loc.resolve_dmc5_input(t)
        if d:
            return d
        p('That folder has no %s in it. Try again.' % env.loc.DMC5_MARKER)
    raise UserError('Devil May Cry 5 was not found. Install it (or point this tool at its folder with --dmc5) and '
                    'try again.')


def find_out(env, given, dmc5):
    if given:
        out = os.path.abspath(given)
    else:
        wilds = env.loc.find_wilds(env.root, env.reg)
        if not wilds:
            raise UserError('Monster Hunter Wilds was not found. Unzip this folder into the Monster Hunter Wilds '
                            'folder (next to MonsterHunterWilds.exe), or choose a folder with --out.')
        out = env.loc.music_dir(wilds)
    problem = env.loc.check_output(out, dmc5)
    if problem:
        raise UserError(problem)
    return out


class UserError(Exception):
    pass


def show_tracks(env, rows, out, backend):
    p = env.print
    p('Battle tracks in your DMC5:')
    for r in rows:
        if not r['present']:
            p('  -  %-38s %s' % (r['title'], need_text(r['bank'], r.get('reason') or 'no_bank', r['id'])))
            continue
        have = existing_format(out, r['id']) if backend.is_complete(r['id']) else None
        state = {'ogg': 'already extracted (Compressed)', 'flac': 'already extracted (Original quality)',
                 None: ''}[have]
        if have and backend.needs_redo(r['id']):
            state = REDO_TEXT
        p('  *  %-38s %s' % (r['title'], state))
    p('')


def run(argv, env=None):
    env = env or Env()
    a = parse_args(argv)
    interactive = not a.yes
    backend = None
    out = None
    log_dir = None                     # where extract-log.txt goes; None = no log
    log_lines = []
    shown = env.print

    def p(*args):
        text = ' '.join(str(x) for x in args)
        log_lines.append(text)
        shown(text)

    def warn():
        for w in backend.warnings():
            p('Warning: %s' % w)

    env.print = p                      # helpers print through env too: everything lands in the log
    try:
        p('DHW Music Extractor %s: DMC5 battle music for Devil Hunter - Wilds' % VERSION)
        p('')
        dmc5 = find_dmc5(env, a.dmc5)
        out = find_out(env, a.out, dmc5)
        if not a.list:
            log_dir = out
        p('DMC5 folder:  %s' % dmc5)
        p('Output folder: %s' % out)
        p('')
        vgm = env.loc.find_vgmstream(env.root)
        enc = env.loc.find_oggenc(env.root)
        if not vgm and not a.list:
            raise UserError('vgmstream-cli.exe is missing from this tool (expected in bin\\vgmstream). '
                            'Unzip the whole download again.')
        if not enc and not a.list:
            raise UserError('dhw_oggenc.exe is missing from this tool (expected in bin). '
                            'Unzip the whole download again.')
        fmt = FORMAT_WORDS[a.format] if a.format else None
        backend = env.backend_factory(dmc5, out, fmt or 'ogg', vgm, enc, a.force)
        paks = backend.paks_read() if hasattr(backend, 'paks_read') else []
        p('DMC5 files read: %s' % (', '.join(paks) if paks else '(none)'))
        p('')
        rows = backend.tracks()
        warn()
        show_tracks(env, rows, out, backend)
        present = [r for r in rows if r['present']]
        if a.list:
            return 0
        if not present:
            raise UserError('None of the DMC5 battle music was found in this install.')

        gone, held = backend.remove_leftover_flacs([r['id'] for r in present])
        if gone:
            p('Removed %d old FLAC file(s) that were already compressed.' % gone)
        if held:
            p('%d old FLAC file(s) are still in use; they are removed on a later run.' % held)

        by_id = {r['id']: r for r in rows}
        if a.theme:
            todo = []
            for name in a.theme:
                tid = backend.resolve(name)
                if tid is None or tid not in by_id:
                    raise UserError('Unknown track "%s". Use --list to see the ids.' % name)
                r = by_id[tid]
                if not r['present']:
                    raise UserError('"%s" %s.' % (r['title'], need_text(r['bank'], r.get('reason') or 'no_bank', tid)))
                todo.append(r)
        else:
            todo = present
        redo = {r['id']: existing_format(out, r['id']) for r in todo if backend.needs_redo(r['id'])}
        if not a.force:
            todo = [r for r in todo if r['id'] in redo or not backend.is_complete(r['id'])]

        failures = []
        if todo:
            flac_mb = sum(r['est_flac_mb'] for r in todo)
            keep_format = False       # unattended redo: a track keeps the format it already has
            if fmt is None:
                if interactive:
                    p('How should the music be saved?')
                    p('  1) Compressed       - Ogg Vorbis, about %s for %s (recommended)'
                      % (fmt_mb(flac_mb * OGG_RATIO), _count(todo)))
                    p('  2) Original quality - lossless FLAC, about %s for %s' % (fmt_mb(flac_mb), _count(todo)))
                    p('"Original quality" is exactly what DMC5 itself plays (it stores its music as Wwise Vorbis);')
                    p('"Compressed" is that, encoded once more as Ogg Vorbis (gapless, hard to tell apart).')
                    c = ask(env, 'Choose 1 or 2 [1]: ', '1')
                    while c not in ('1', '2'):
                        c = ask(env, 'Please type 1 or 2 [1]: ', '1')
                    fmt = 'ogg' if c == '1' else 'flac'
                    p('')
                else:
                    fmt = 'ogg'
                    keep_format = True
            backend.a.format = fmt
            size = flac_mb * (OGG_RATIO if fmt == 'ogg' else 1)
            if interactive and not ask_yes(env, 'Extract %s (about %s)?' % (_count(todo), fmt_mb(size)), True):
                p('Nothing extracted.')
                return 0
            p('')
            for i, r in enumerate(todo, 1):
                p('[%d/%d] %s' % (i, len(todo), r['title']))
                backend.a.format = (keep_format and redo.get(r['id'])) or fmt
                try:
                    backend.extract(r['id'])
                except KeyboardInterrupt:
                    raise
                except Exception as e:  # keep going: one broken track shouldn't lose the others
                    failures.append(r['title'])
                    p('  FAILED: %s' % e)
                    log_lines.append(traceback.format_exc())
                warn()
            p('')
        else:
            p('Every track you have is already extracted.')

        # 4b: tracks saved earlier as Original quality can be compressed
        if fmt != 'flac':
            flacs = [r for r in present if backend.is_complete(r['id']) and existing_format(out, r['id']) == 'flac']
            if flacs:
                mb = sum(folder_mb(os.path.join(out, r['id'])) for r in flacs)
                freed = mb * (1 - OGG_RATIO)
                if a.compress_original or (interactive and ask_yes(
                        env, 'Compress the %s saved as Original quality (frees about %s)?'
                        % (_count(flacs), fmt_mb(freed)), False)):
                    p('Compressing %s...' % _count(flacs))
                    bad = backend.compress([r['id'] for r in flacs])
                    for t in bad:
                        failures.append(by_id[t]['title'] + ' (compress)')
                    p('Done compressing.')
        absent, help_lines = ([], []) if a.theme else missing_help(rows)
        if absent:
            p('')
            p('NOT EXTRACTED: %s' % ', '.join(absent))
            for line in help_lines:
                p(line)
        if failures:
            p('')
            p('These did not finish: %s' % ', '.join(failures))
            p('Run the tool again to retry them; finished tracks are skipped.')
        if absent or failures:
            p('')
            p('A copy of this summary is saved in %s' % log_path(out))
            p('If you ask for help, send that file.')
            return 1
        p('All done. Start Monster Hunter Wilds; Devil Hunter - Wilds will find the music.')
        p('A copy of this summary is saved in %s' % log_path(out))
        return 0
    except UserError as e:
        p('')
        p('Problem: %s' % e)
        return 1
    except KeyboardInterrupt:
        p('\nStopped.')
        return 1
    except Exception as e:
        p('')
        p('Something went wrong: %s' % e)
        log_dir = out or env.root or env.loc.TOOL_ROOT
        p('The details are saved in %s' % log_path(log_dir))
        p('If this keeps happening, send that file to the mod author.')
        log_lines.append(traceback.format_exc())
        return 1
    finally:
        env.print = shown
        if log_dir:
            write_log(log_dir, log_lines)
        if backend is not None:
            try:
                backend.close()
            except Exception:
                pass


def log_path(out):
    return os.path.join(out, LOG_NAME)


def write_log(out, lines):
    """Save the console text next to the music (best effort; never fails the run)."""
    try:
        os.makedirs(out, exist_ok=True)
        with open(log_path(out), 'w', encoding='utf-8') as f:
            f.write('\n'.join(lines) + '\n')
    except OSError:
        pass


def _count(rows):
    return '%d track%s' % (len(rows), '' if len(rows) == 1 else 's')


def main(argv=None, env=None):
    argv = sys.argv[1:] if argv is None else argv
    env = env or Env()
    code = run(argv, env)
    # The .bat does the pausing itself (it also has to when Python never gets this far) and says so with DHW_BAT.
    if not ({'--yes', '-y', '--no-pause'} & set(argv)) and not os.environ.get('DHW_BAT'):
        try:
            env.input('\nPress Enter to close...')
        except EOFError:
            pass
    return code


if __name__ == '__main__':
    sys.exit(main())
