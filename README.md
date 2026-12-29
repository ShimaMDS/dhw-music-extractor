# DHW Music Extractor

Extracts Devil May Cry 5's battle music from **your own** DMC5 install for the Monster Hunter Wilds mod
**Devil Hunter - Wilds** (DHW). No DMC5 music ships with the mod or this tool. It reads DMC5's `.pak` files and never
writes to the DMC5 folder.

Up to 21 tracks, depending on what your DMC5 has:

| Tracks | Where DMC5 keeps them |
| --- | --- |
| Devil Trigger, Subhuman, Crimson Cloud (rank-driven), Silver Bullet | the base game (`re_chunk_000.pak`) |
| Bury the Light (rank-driven), Vergil Battle-1 (DMC3 SE), Beowulf Battle, Let's Just See, Devils Never Cry HR/HM Ver. | DMC5's latest update (`re_chunk_000.pak.patch_005.pak`) |
| 12 tracks from Devil May Cry 1 to 4 | the four Battle Tracks DLC packs, 3 each |

The rank-driven themes are saved as stems plus a manifest of DMC5's music logic, the others as intro + loop.

## For players

1. Download `DHW Music Extractor <version>.zip` and unzip the folder into your Monster Hunter Wilds folder (next to
   `MonsterHunterWilds.exe`); elsewhere works too, the tool then finds Wilds through Steam.
2. Double-click **`Extract DMC5 Music.bat`**. It finds DMC5 (Steam; otherwise drag its folder into the window), lists
   which battle tracks you have, and asks one question:
   - **Compressed**: Ogg Vorbis, about a quarter of the FLAC size (recommended);
   - **Original quality**: lossless FLAC, about 970 MB for all 21 tracks. This is the PCM exactly as DMC5's own
     decoder gives it (DMC5 stores its music as Wwise Vorbis, so it is the best copy there is); Compressed is that,
     encoded once more as gapless Ogg Vorbis.
3. Confirm, wait a few minutes. The music lands in `<Wilds>\reframework\data\DevilHunterWilds\music\`.

Run it again to add newly bought DLC tracks (finished tracks are skipped). Tracks saved as Original quality can be
compressed later (the tool offers it). A track that an older version of this tool got wrong is offered again.

Options: `--list`, `--all-battle`, `--theme ID`, `--format ogg|flac`, `--compress-original`, `--force` (redo finished
tracks), `--yes` (no questions), `--no-pause`, `--dmc5 FOLDER`, `--out FOLDER`.

Redoing a track needs Monster Hunter Wilds closed if the game is using that track; the earlier copy stays until the new
one is complete.

## If something is missing

The tool names what it could not extract and why, and exits with an error.

- **Devil Trigger, Subhuman or Crimson Cloud:** DMC5's files are incomplete, or a DMC5 music mod may have replaced
  them. In Steam: Devil May Cry 5 > Properties > Installed Files > "Verify integrity of game files", or remove the mod.
- **Bury the Light:** DMC5's latest update file (`re_chunk_000.pak.patch_005.pak`) is missing. Verify the game files.
- **Battle Tracks packs:** you get the packs you own.

The window text (including which DMC5 `.pak` files were read, and the details of any unexpected error) is saved as
`extract-log.txt` in the music folder; send that file when asking for help.

## Development

Building the release: `native\oggenc\build.ps1`, then `package\make_release.ps1` (version: `VERSION` in
`extractor\dhw_music.py`). The release bundles Python 3.14, vgmstream and our own `dhw_oggenc.exe`.

The engine can be run on its own (Python 3.14; vgmstream from `DHW_VGMSTREAM` or `dev_paths.local.json`):

```
py -3.14 -I extractor\extract_dmc5_music.py --list | --theme ID | --all-battle [--force]
   [--dmc5 DIR] [--out DIR] [--format ogg|flac] [--quality 6] [--structure-only] [--keep-work]
   [--vgmstream EXE] [--oggenc EXE] [--wwiser PYZ]
py -3.14 -I extractor\compress_music.py --all [--delete-flac]      # FLAC -> gapless-checked Ogg Vorbis
py -3.14 -I extractor\normalize_music.py [music folder]            # recompute the per-track gain (mix_gain_db)
py -3.14 -I extractor\summarize_manifest.py manifest.json          # print a manifest readably
```

Tests (each prints `ok`): `tests\test_front_end.py`, `tests\test_engine.py`, `tests\test_locate.py`,
`tests\test_release.py`, `native\oggenc\test_oggenc.py` (needs ffmpeg).

## Files
- `extractor\`: the tool (`dhw_music.py`, the engine `extract_dmc5_music.py`, helpers).
- `package\`: the release script and the player's `README.txt`.
- `native\oggenc\`: our Ogg / FLAC encoder.
- `licenses\`: licence texts of the bundled libraries (`THIRD_PARTY.md`).
- `docs\manifest-format.md`: the `dhw-music-1` manifest, the contract with the mod's `music.lua`.
- `docs\spec-public.md`: the plan the public build was made from.

## Credits
wwiser (bnnm) and its DMC5 name list were used for research; vgmstream decodes DMC5's Wwise Vorbis audio. See
`THIRD_PARTY.md`. DMC5 and its music are Capcom's.

## Licence
MIT (`LICENSE`), for this repository's code only.
