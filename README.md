# DHW Music Extractor

Extracts Devil May Cry 5's battle music from **your own** DMC5 install for the Monster Hunter Wilds mod
**Devil Hunter - Wilds** (DHW): the four rank-driven themes (Devil Trigger, Subhuman, Crimson Cloud, and Vergil's rank-driven Bury the Light) as
stems plus a manifest of DMC5's music logic, and every battle-music DLC track you own (Bury the Light and the 15
jukebox tracks) as intro + loop. No DMC5 music ships with the mod or this tool.

It reads DMC5's `.pak` files and never writes to the DMC5 folder.

## For players

1. Download `DHW Music Extractor <version>.zip` and unzip the folder into your Monster Hunter Wilds folder (next to
   `MonsterHunterWilds.exe`); elsewhere works too, the tool then finds Wilds through Steam.
2. Double-click **`Extract DMC5 Music.bat`**. It finds DMC5 (Steam; otherwise drag its folder into the window), lists
   which battle tracks you own, and asks one question:
   - **Compressed**: Ogg Vorbis, about 210 MB for all 20 tracks (recommended);
   - **Original quality**: lossless FLAC, about 860 MB. This is the PCM exactly as DMC5's own decoder gives it (DMC5
     stores its music as Wwise Vorbis, so it is the best copy there is); Compressed is that, encoded once more as
     gapless Ogg Vorbis.
3. Confirm, wait a few minutes. The music lands in `<Wilds>\reframework\data\DevilHunterWilds\music\`.

Run it again to add DLC tracks or finished-track skipping; tracks saved as Original quality can be compressed later
(the tool offers it). Flags: `--list`, `--all-battle`, `--theme ID`, `--format ogg|flac`, `--dmc5`, `--out`, `--yes`,
`--compress-original`, `--force`. The tool only reads DMC5; it never writes into its folder.

If Devil Trigger, Subhuman, Crimson Cloud or Bury the Light are not found, the tool says so at the end and exits with an
error: these themes come from DMC5's latest update (`re_chunk_000.pak.patch_005.pak`). In Steam, use Devil May Cry 5 >
Properties > Installed Files > "Verify integrity of game files", then run the tool again. The window text (including
which DMC5 `.pak` files were read) is also saved as `extract-log.txt` in the music folder; send that file when asking for help.

Building the release: `native\oggenc\build.ps1`, then `package\make_release.ps1` (see `package\`).

> Status of the developer prototype below: **prototype**. It works on the developer's PC only (Python 3.14, wwiser, vgmstream and ffmpeg at fixed
> paths). The public, double-click version is specified in `docs/spec-public.md`.

## Prototype usage (dev)

```
py -3.14 -I extractor\extract_dmc5_music.py --list                 # every battle track in this DMC5 install
py -3.14 -I extractor\extract_dmc5_music.py --theme ID             # one track (ids from --list)
py -3.14 -I extractor\extract_dmc5_music.py --all-battle [--force] # every present track, skipping finished ones
   [--dmc5 DIR] [--out DIR] [--format flac|wav|ogg] [--quality 6] [--keep-flac] [--structure-only] [--keep-work]
   [--wwiser PYZ] [--vgmstream EXE] [--ffmpeg EXE]
py -3.14 -I extractor\compress_music.py --all [--delete-flac]      # FLAC -> gapless-checked Ogg Vorbis
py -3.14 -I extractor\normalize_music.py [music folder]            # per-track makeup gain (mix_gain_db)
py -3.14 -I extractor\summarize_manifest.py manifest.json          # print a manifest readably
```

Default output: `<Wilds>\reframework\data\DevilHunterWilds\music\<track id>\` (`manifest.json` + `audio\`).

## Files
- `extractor\`: the tool (`extract_dmc5_music.py`) and its helpers.
- `docs\manifest-format.md`: the `dhw-music-1` manifest, the contract with the mod's `music.lua`.
- `docs\spec-public.md`: the plan for the public build (own bank reader, own Ogg encoder, Steam detection, launcher).

## Credits
wwiser (bnnm) and its DMC5 name list were used for research; vgmstream decodes DMC5's Wwise Vorbis audio; ffmpeg
encodes in the prototype. See `THIRD_PARTY.md`. DMC5 and its music are Capcom's.

## Licence
MIT (`LICENSE`), for this repository's code only.
