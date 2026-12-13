"""Tests for extractor\\locate.py with fake Steam folders in a temp dir. Prints `ok`; exits non-zero on failure."""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'extractor'))
import locate  # noqa: E402


def touch(path, text=''):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        f.write(text)


def main():
    with tempfile.TemporaryDirectory() as tmp:
        steam = os.path.join(tmp, 'Steam')
        lib2 = os.path.join(tmp, 'Games', 'SteamLibrary')
        # libraryfolders.vdf (new format) with a second library holding DMC5
        touch(os.path.join(steam, 'steamapps', 'libraryfolders.vdf'),
              '"libraryfolders"\n{\n\t"0"\n\t{\n\t\t"path"\t\t"%s"\n\t\t"apps"\n\t\t{\n\t\t\t"228980"\t"1"\n\t\t}\n\t}\n'
              '\t"1"\n\t{\n\t\t"path"\t\t"%s"\n\t\t"label"\t\t""\n\t}\n}\n'
              % (steam.replace('\\', '\\\\'), lib2.replace('\\', '\\\\')))
        touch(os.path.join(lib2, 'steamapps', 'appmanifest_601150.acf'),
              '"AppState"\n{\n\t"appid"\t"601150"\n\t"installdir"\t"Devil May Cry 5"\n}\n')
        dmc5 = os.path.join(lib2, 'steamapps', 'common', 'Devil May Cry 5')
        touch(os.path.join(dmc5, 're_chunk_000.pak'))
        # Wilds in the main library
        touch(os.path.join(steam, 'steamapps', 'appmanifest_2246340.acf'),
              '"AppState"\n{\n\t"installdir"\t"MonsterHunterWilds"\n}\n')
        wilds = os.path.join(steam, 'steamapps', 'common', 'MonsterHunterWilds')
        touch(os.path.join(wilds, 'MonsterHunterWilds.exe'))

        def reg(hive, key, value):
            if hive == 'HKCU' and value == 'SteamPath':
                return steam.replace('\\', '/')          # Steam writes forward slashes here
            return None

        def noreg(hive, key, value):
            return None

        # VDF parser
        v = locate.parse_vdf('"A"\n{\n "b" "c\\\\d"\n "E" { "f" "g" }\n}')
        assert v == {'a': {'b': 'c\\d', 'e': {'f': 'g'}}}, v

        assert locate.steam_roots(reg) == [os.path.normpath(steam)]
        libs = locate.library_folders(os.path.normpath(steam))
        assert os.path.normpath(lib2) in libs and len(libs) == 2, libs
        assert locate.find_dmc5(reg) == dmc5, locate.find_dmc5(reg)
        assert locate.find_dmc5(noreg) is None
        assert locate.find_steam_app('601150', reg) == dmc5
        assert locate.find_steam_app('999', reg) is None

        # installdir present but folder without the marker
        os.remove(os.path.join(dmc5, 're_chunk_000.pak'))
        assert locate.find_dmc5(reg) is None
        touch(os.path.join(dmc5, 're_chunk_000.pak'))

        # Wilds: walk up from the tool folder, else Steam
        tool = os.path.join(wilds, 'DHW Music Extractor', 'extractor')
        os.makedirs(tool)
        assert locate.find_wilds(tool, noreg) == wilds
        elsewhere = os.path.join(tmp, 'Downloads', 'tool')
        os.makedirs(elsewhere)
        assert locate.find_wilds(elsewhere, noreg) is None
        assert locate.find_wilds(elsewhere, reg) == os.path.normpath(wilds)
        out = locate.music_dir(wilds)
        assert out.endswith(os.path.join('reframework', 'data', 'DevilHunterWilds', 'music'))

        # output must not be inside DMC5
        assert locate.check_output(os.path.join(dmc5, 'x'), dmc5)
        assert locate.check_output(dmc5, dmc5)
        assert locate.check_output(out, dmc5) is None
        assert locate.check_output(dmc5 + ' copy', dmc5) is None      # prefix-only match is not inside

        # drag-and-drop input
        assert locate.resolve_dmc5_input('  "%s"  ' % dmc5) == dmc5
        assert locate.resolve_dmc5_input(os.path.join(dmc5, 're_chunk_000.pak')) == dmc5
        assert locate.resolve_dmc5_input(os.path.join(lib2, 'steamapps', 'common')) == dmc5
        assert locate.resolve_dmc5_input(tmp) is None
        assert locate.resolve_dmc5_input('') is None

        # tools next to the script
        root = os.path.join(tmp, 'tool_root')
        assert locate.find_tool(os.path.join('bin', 'x.exe'), [], root) is None
        fb = os.path.join(tmp, 'dev', 'x.exe')
        touch(fb)
        assert locate.find_tool(os.path.join('bin', 'x.exe'), [fb], root) == fb
        touch(os.path.join(root, 'bin', 'x.exe'))
        assert locate.find_tool(os.path.join('bin', 'x.exe'), [fb], root) == os.path.join(root, 'bin', 'x.exe')
    print('ok')


if __name__ == '__main__':
    try:
        main()
    except AssertionError as e:
        print('FAIL', e)
        sys.exit(1)
