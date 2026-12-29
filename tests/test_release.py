"""Tests package\\make_release.ps1 (on a copy of the repo, building into a temp folder) and the .bat's pausing.
Needs the cached downloads in package\\cache and a built dhw_oggenc.exe. Prints `ok`; exits non-zero on failure."""
import getpass
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
OGGENC = os.path.join(REPO, 'native', 'oggenc', 'build', 'dhw_oggenc.exe')


def copy_repo(dst):
    for name in ('extractor', 'licenses'):
        shutil.copytree(os.path.join(REPO, name), os.path.join(dst, name), ignore=shutil.ignore_patterns('__pycache__'))
    shutil.copytree(os.path.join(REPO, 'package'), os.path.join(dst, 'package'))
    for name in ('Extract DMC5 Music.bat', 'LICENSE', 'THIRD_PARTY.md'):
        shutil.copyfile(os.path.join(REPO, name), os.path.join(dst, name))


def build(repo, out):
    r = subprocess.run(['powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File',
                        os.path.join(repo, 'package', 'make_release.ps1'), '-OutDir', out, '-OggEnc', OGGENC],
                       capture_output=True, text=True, errors='replace')
    return r.returncode, r.stdout + r.stderr


def test_release(tmp):
    repo, out = os.path.join(tmp, 'repo'), os.path.join(tmp, 'out')
    copy_repo(repo)
    code, text = build(repo, out)
    assert code == 0, text
    zips = [n for n in os.listdir(out) if n.endswith('.zip')]
    with open(os.path.join(REPO, 'extractor', 'dhw_music.py'), encoding='utf-8') as f:
        version = re.search(r"^VERSION = '([^']+)'", f.read(), re.M).group(1)
    assert zips == ['DHW Music Extractor %s.zip' % version], zips
    zpath = os.path.join(out, zips[0])
    with zipfile.ZipFile(zpath) as z:
        names = {n.replace('\\', '/').split('/', 1)[1] for n in z.namelist()}
    for n in os.listdir(os.path.join(REPO, 'licenses')):
        assert 'licenses/' + n in names, n
    assert not [n for n in names if '__pycache__' in n or n.endswith('.json')], names

    before = os.path.getsize(zpath), os.path.getmtime(zpath)
    code, text = build(repo, out)
    assert code != 0 and 'already exists' in text, text
    assert (os.path.getsize(zpath), os.path.getmtime(zpath)) == before

    os.remove(zpath)
    missing = os.path.join(repo, 'licenses', 'opus-1.6.1-COPYING.txt')
    os.rename(missing, missing + '.away')
    code, text = build(repo, out)
    assert code != 0 and 'release is missing' in text and not os.path.exists(zpath), text
    os.rename(missing + '.away', missing)

    # planted paths / the user name (put together here so that this file holds none of them)
    locate = os.path.join(repo, 'extractor', 'locate.py')
    with open(locate, 'rb') as f:
        clean = f.read()
    for planted in ('J' + ':\\Games', 'J' + ':/x', 'C' + ':\\Users\\somebody', 'c' + ':\\\\users\\\\x',
                    getpass.getuser()):
        with open(locate, 'wb') as f:
            f.write(clean + ('# %s\n' % planted).encode('utf-8'))
        code, text = build(repo, out)
        assert code != 0 and 'personal path' in text and not os.path.exists(zpath), (planted, text)


def test_bat(tmp):
    """The .bat pauses once at the end, and not at all with --yes / -y / --no-pause; python is told not to pause."""
    tool = os.path.join(tmp, 'tool dir')
    os.makedirs(os.path.join(tool, 'extractor'))
    shutil.copyfile(os.path.join(REPO, 'Extract DMC5 Music.bat'), os.path.join(tool, 'Extract DMC5 Music.bat'))
    subprocess.run('mklink /J "%s" "%s"' % (os.path.join(tool, 'python'), sys.base_prefix), shell=True, check=True,
                   capture_output=True)
    try:
        with open(os.path.join(tool, 'extractor', 'dhw_music.py'), 'w') as f:
            f.write('import os, sys\nprint("BAT=%s" % os.environ.get("DHW_BAT"))\n'
                    'for a in sys.argv[1:]:\n    print("ARG=" + a)\n'
                    'sys.exit(1 if "--fail" in sys.argv else 0)\n')

        def run(args):
            r = subprocess.run('"%s" %s' % (os.path.join(tool, 'Extract DMC5 Music.bat'), args), shell=True,
                               stdin=subprocess.DEVNULL, capture_output=True, text=True, errors='replace')
            pauses = r.stdout.count('. . .')          # pause's prompt ends so in every Windows language
            return r.returncode, pauses, r.stdout
        for args, code, pauses in (('', 0, 1), ('--fail', 1, 1), ('--yes', 0, 0), ('--yes --fail', 1, 0),
                                   ('-y', 0, 0), ('--no-pause --fail', 1, 0), ('--out "C:\\a b" --theme nero', 0, 1),
                                   ('--out "C:\\a b" --NO-PAUSE', 0, 0),
                                   # brackets, quoted or not, must not end the .bat's argument loop
                                   ('--dmc5 C:\\DMC5(2019)\\x --yes', 0, 0), ('--dmc5 C:\\DMC5(2019)\\x', 0, 1),
                                   ('--dmc5 "C:\\DMC 5 (2019)" --yes', 0, 0)):
            got = run(args)
            assert got[:2] == (code, pauses) and 'BAT=1' in got[2], (args, got)
            folder = args.partition('--dmc5 ')[2].replace(' --yes', '').strip('"')
            assert not folder or 'ARG=%s\n' % folder in got[2], (args, got)      # python still gets every argument
        with open(os.path.join(REPO, 'Extract DMC5 Music.bat'), 'rb') as f:
            data = f.read()
        assert data.count(b'\n') == data.count(b'\r\n'), 'the .bat needs CRLF line ends (cmd can miss labels)'
    finally:
        os.rmdir(os.path.join(tool, 'python'))       # the junction only, never its target


def main():
    if os.name != 'nt':
        print('ok (skipped: Windows only)')
        return
    with tempfile.TemporaryDirectory() as tmp:
        test_bat(tmp)
        test_release(tmp)
    print('ok')


if __name__ == '__main__':
    try:
        main()
    except AssertionError as e:
        print('FAIL', e)
        sys.exit(1)
