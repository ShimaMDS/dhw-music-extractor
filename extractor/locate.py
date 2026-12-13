"""DHW Music Extractor: find DMC5, Monster Hunter Wilds, the output folder and the helper tools.

Stdlib only. Everything that touches the registry or the disk takes an injectable argument so tests can fake it.
"""
import os
import re

DMC5_APPID = '601150'
WILDS_APPID = '2246340'
DMC5_MARKER = 're_chunk_000.pak'
WILDS_EXE = 'MonsterHunterWilds.exe'
MUSIC_SUBPATH = os.path.join('reframework', 'data', 'DevilHunterWilds', 'music')

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL_ROOT = os.path.dirname(HERE)          # the folder holding `extractor\`, `bin\`, `python\`

def dev_path(key):
    """A developer's own tool path, used only when the tool is missing next to the script (not part of the public
    build's behaviour): the environment variable DHW_<KEY> (e.g. DHW_VGMSTREAM), else `key` in dev_paths.local.json at
    the repo root (git-ignored, so no personal paths are published). Returns a list (empty when neither is set)."""
    p = os.environ.get('DHW_' + key.upper())
    if p:
        return [p]
    try:
        import json
        with open(os.path.join(TOOL_ROOT, 'dev_paths.local.json'), encoding='utf-8') as f:
            p = json.load(f).get(key)
    except (OSError, ValueError):
        p = None
    return [p] if p else []


# Dev-PC fallbacks, used only when the tool is missing next to the script. Not part of the public build's behaviour.
DEV_VGMSTREAM = dev_path('vgmstream')
DEV_OGGENC = [os.path.join(TOOL_ROOT, 'native', 'oggenc', 'build', 'dhw_oggenc.exe')]


# ------------------------------------------------------------------------------------------------ VDF / registry

_VDF_TOKEN = re.compile(r'"((?:[^"\\]|\\.)*)"|([{}])|//[^\n]*')


def parse_vdf(text):
    """Parse Valve's KeyValues text (libraryfolders.vdf, appmanifest_*.acf) into nested dicts. Keys are lower-cased
    (Steam writes both "AppState" and "appstate" over the years); repeated keys: the last wins."""
    root = {}
    stack = [root]
    key = None
    for m in _VDF_TOKEN.finditer(text):
        if m.group(1) is not None:
            s = re.sub(r'\\(.)', lambda x: {'n': '\n', 't': '\t'}.get(x.group(1), x.group(1)), m.group(1))
            if key is None:
                key = s
            else:
                stack[-1][key.lower()] = s
                key = None
        elif m.group(2) == '{':
            d = {}
            if key is not None:
                stack[-1][key.lower()] = d
            stack.append(d)
            key = None
        elif m.group(2) == '}':
            if len(stack) > 1:
                stack.pop()
            key = None
    return root


def default_registry(hive, subkey, value):
    """Read one string value; hive is 'HKCU' or 'HKLM'. None if missing (or not on Windows)."""
    try:
        import winreg
    except ImportError:
        return None
    h = {'HKCU': winreg.HKEY_CURRENT_USER, 'HKLM': winreg.HKEY_LOCAL_MACHINE}[hive]
    try:
        with winreg.OpenKey(h, subkey) as k:
            v, _ = winreg.QueryValueEx(k, value)
            return str(v) if v else None
    except OSError:
        return None


def steam_roots(reg=None):
    """Steam install folders found in the registry (existing ones only)."""
    reg = reg or default_registry
    cands = [reg('HKCU', r'Software\Valve\Steam', 'SteamPath'),
             reg('HKLM', r'SOFTWARE\WOW6432Node\Valve\Steam', 'InstallPath'),
             reg('HKLM', r'SOFTWARE\Valve\Steam', 'InstallPath')]
    out = []
    for c in cands:
        if c:
            c = os.path.normpath(c)
            if os.path.isdir(c) and c not in out:
                out.append(c)
    return out


def library_folders(steam_root):
    """Every Steam library folder of this Steam install (its own folder first)."""
    libs = [steam_root]
    vdf = os.path.join(steam_root, 'steamapps', 'libraryfolders.vdf')
    try:
        with open(vdf, encoding='utf-8', errors='replace') as f:
            data = parse_vdf(f.read())
    except OSError:
        return libs
    lf = data.get('libraryfolders', {})
    for k, v in lf.items():
        p = None
        if isinstance(v, dict):
            p = v.get('path')
        elif k.isdigit():          # the old format: "1" "D:\\SteamLibrary"
            p = v
        if p:
            p = os.path.normpath(p)
            if p not in libs:
                libs.append(p)
    return libs


def find_steam_app(appid, reg=None):
    """The install folder of a Steam app, via appmanifest_<appid>.acf in any library; None if not installed."""
    for root in steam_roots(reg):
        for lib in library_folders(root):
            acf = os.path.join(lib, 'steamapps', 'appmanifest_%s.acf' % appid)
            try:
                with open(acf, encoding='utf-8', errors='replace') as f:
                    state = parse_vdf(f.read()).get('appstate', {})
            except OSError:
                continue
            name = state.get('installdir')
            if name:
                d = os.path.join(lib, 'steamapps', 'common', name)
                if os.path.isdir(d):
                    return d
    return None


# ------------------------------------------------------------------------------------------------ DMC5 / Wilds

def is_dmc5_folder(path):
    return bool(path) and os.path.isfile(os.path.join(path, DMC5_MARKER))


def find_dmc5(reg=None):
    """DMC5's folder from Steam, or None."""
    d = find_steam_app(DMC5_APPID, reg)
    return d if is_dmc5_folder(d) else None


def clean_dropped_path(text):
    """What a player pastes or drags into the console: strip quotes and spaces; a dropped file stands for its folder;
    a dropped Steam folder `...\\common` is not accepted (the caller checks the marker)."""
    t = (text or '').strip().strip('"').strip("'").strip()
    t = os.path.expandvars(t)
    if not t:
        return None
    t = os.path.normpath(t)
    if os.path.isfile(t):
        t = os.path.dirname(t)
    return t


def resolve_dmc5_input(text):
    """A player-supplied DMC5 folder -> the folder holding re_chunk_000.pak, or None."""
    p = clean_dropped_path(text)
    if not p:
        return None
    if is_dmc5_folder(p):
        return p
    # one level down: they gave `...\common` or the library, or a parent folder
    try:
        for n in sorted(os.listdir(p)):
            c = os.path.join(p, n)
            if os.path.isdir(c) and is_dmc5_folder(c) and n.lower().startswith('devil may cry 5'):
                return c
    except OSError:
        pass
    return None


def is_wilds_folder(path):
    return bool(path) and os.path.isfile(os.path.join(path, WILDS_EXE))


def find_wilds(start=None, reg=None):
    """Walk up from `start` (default: this tool's folder) to a folder with MonsterHunterWilds.exe; else Steam."""
    p = os.path.abspath(start or TOOL_ROOT)
    while True:
        if is_wilds_folder(p):
            return p
        parent = os.path.dirname(p)
        if parent == p:
            break
        p = parent
    d = find_steam_app(WILDS_APPID, reg)
    return d if is_wilds_folder(d) else None


def music_dir(wilds):
    return os.path.join(wilds, MUSIC_SUBPATH)


def is_inside(path, folder):
    p, f = os.path.normcase(os.path.abspath(path)), os.path.normcase(os.path.abspath(folder))
    return p == f or p.startswith(f.rstrip('\\/') + os.sep)


def check_output(out, dmc5):
    """None if `out` is fine, else a plain-words problem. Never write into DMC5's folder."""
    if dmc5 and is_inside(out, dmc5):
        return 'The output folder is inside the DMC5 folder. This tool never writes there; choose another folder.'
    return None


# ------------------------------------------------------------------------------------------------ helper tools

def find_tool(rel, dev_fallbacks=(), root=None):
    """`rel` (e.g. 'bin\\dhw_oggenc.exe') next to the script (under the tool root); else the first existing dev
    fallback; else None."""
    p = os.path.join(root or TOOL_ROOT, rel)
    if os.path.isfile(p):
        return p
    for f in dev_fallbacks:
        if os.path.isfile(f):
            return f
    return None


def find_vgmstream(root=None):
    return find_tool(os.path.join('bin', 'vgmstream', 'vgmstream-cli.exe'), DEV_VGMSTREAM, root)


def find_oggenc(root=None):
    return find_tool(os.path.join('bin', 'dhw_oggenc.exe'), DEV_OGGENC, root)
