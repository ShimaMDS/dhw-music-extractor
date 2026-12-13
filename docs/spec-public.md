# Spec: the public DHW Music Extractor (written 2026-12-09, not started)

Goal: a player with no Python, no ffmpeg and no modding tools double-clicks one file and gets DMC5's battle music
extracted from **their own** DMC5 install into Wilds, ready for Devil Hunter - Wilds (DHW). Nothing from DMC5 ships.

Today (the prototype in `extractor\`) it only runs on the dev PC: it needs Python 3.14, **wwiser** (no licence: can't
be bundled), **vgmstream-cli** and **ffmpeg** at hard-coded paths, and the DMC5 path is hard-coded.

Build order: A and B are independent (two builders in parallel); C uses their interfaces as written here and can start
at the same time on the parts that don't need them. The main session reviews and runs the acceptance tests.

## A. Our own Wwise bank reader (replaces wwiser)

New module `extractor\wwise_bnk.py`: parse a Wwise v125 (DMC5) `.bnk` (BKHD / DIDX / DATA / HIRC) from bytes and build
the same model the prototype's `Bank` class builds from wwiser's XML.

- **Interface**: `class BinBank(bnk_bytes)` with the same public behaviour as `Bank` in `extract_dmc5_music.py`:
  `objs` (id -> object; `kind(i)` returns the same strings: `CAkEvent`, `CAkAction*`, `CAkMusicSwitchCntr`,
  `CAkMusicRanSeqCntr`, `CAkMusicSegment`, `CAkMusicTrack`, `CAkState`, ...), `event_target(event_id)`, `walk(i)`,
  `nodes` (identical dicts), `decision_tree`, `pl_item`. Also everything the rest of the extractor reads from a bank
  (grep `bank.` / `self.objs` / `o.get('name')`: `summarize_switch`, `is_silent`, `build_manifest`, `add_node`,
  `discover_extra` lists event ids by kind). If a function reads XML elements directly, give `BinBank` a small helper
  and change the caller in both paths, keeping the XML path working for the test below.
- Objects and fields needed (all v125): Event (action ids), Action (play: `idExt` target), MusicSwitchCntr (children,
  `ulGroup` args, decision tree with `key` / `audioNodeId`, `bIsContinuePlayback`, transition rules), MusicRanSeqCntr
  (children, playlist item tree: `playlistItemID`, `SegmentID`, `eRSType`, `Loop`, `Weight`, `wAvoidRepeatCount`,
  `bIsShuffle`, rules), MusicSegment (`fDuration`, markers `id` / `fPosition` / `pMarkerName`, children), MusicTrack
  (`AkTrackSrcInfo` clips, `AkBankSourceData` stream type, `AkClipAutomation`, `eTrackType`, `numSubTrack`), the shared
  NodeBaseParams parts the model reads (`NodeInitialParams` prop bundle -> `props`, `InitialRTPC` with graph points,
  `eScaling`, `ParamID`, `rtpcAccum`, `RTPCID`; `StateChunk` groups / states / `ulStateInstanceID`), `AkMeterInfo`
  + `bMeterInfoFlag`, transition rule fields (`srcID` / `dstID`, src and dst rule, fades, `AkMusicTransitionObject`),
  and CAkState objects (prop bundle values). Enum fields must come out as the same names the XML shows in
  `valuefmt` (e.g. `eSyncType`, `eFadeCurve`, `eEntryType`, `eRSType`, `eScaling`, `Interp`, prop ids `Volume`...).
- **Format reference**: wwiser's source (`..\dhw\native\third_party\wwiser-dl\wwiser.pyz`, a zip; `wparser.py`,
  `bnode_*`) read **as a format description only**. It has no licence, so write our own code; don't copy its code.
  The XML dumps (run wwiser locally: `py -3.14 -I wwiser.pyz -d xml -dn NAME NAME.bnk` in a scratch folder) show every
  field with its byte offset (`offset` attributes): use them to check the parser field by field.
- Banks: `bgm_ingame`, `bgm_dlc_set_01` .. `04`, `bgm_dlc_set_05_bst` (read from DMC5's paks by `PakSet`).
- **Acceptance**: a test script `tests\compare_banks.py` loads each bank both ways (XML `Bank` and `BinBank`) and
  checks, for all 20 tracks (`THEMES`) and their risers: `walk()` gives `==` node dicts, and `build_manifest` gives
  `==` manifests (`json.dumps(sort_keys=True)` equal). Prints `ok` per bank. Unknown object types are skipped by size.

## B. Our own encoder, Ogg Vorbis and FLAC (replaces ffmpeg)

New `native\oggenc\`: a small console exe `dhw_oggenc.exe`, MSVC x64, static CRT, built from **libogg 1.3.5**,
**libvorbis 1.3.7** and **libFLAC 1.4.3** (all BSD; download the release tarballs from downloads.xiph.org or xiph's
GitHub tags, record their sha256 in `native\oggenc\SOURCES.md`, keep them in `native\third_party\*-dl\` (gitignored),
extracted by the build). vgmstream's `libvorbis.dll` can't be used: it has no `vorbis_encode_*` (no libvorbisenc).
FLAC is there for the launcher's "Original quality" choice (the user, 2026-12-13; section C.4): without it, lossless
output would need ffmpeg in the public package.

- CLI: `dhw_oggenc.exe [--flac | --quality Q] [--stats-only] in.wav [out.ogg|out.flac]`. Input: 16-bit PCM WAV, 1, 2
  or 4 channels, any rate (48 kHz in practice). 4 channels = quad FL FR RL RR, which is already Vorbis' order: no remix.
  `--quality` = libvorbis VBR quality as ffmpeg's `-q:a` (default 6 -> `vorbis_encode_init_vbr(..., 0.6)`).
  `--flac` = libFLAC, compression level 5 (as the dev extractor's ffmpeg), 16-bit; for 4 channels write the
  `WAVEFORMATEXTENSIBLE_CHANNEL_MASK` Vorbis comment `0x0033` (FL FR BL BR) so decoders read quad, as ffmpeg's
  `channelmap ... quad` does today (the plugin's FLAC path reads the first four channels as FL FR BL BR either way).
- `dhw_oggenc.exe --decode in.flac out.wav` (added with C, 2026-12-14): 16-bit FLAC (1, 2 or 4 channels) -> PCM WAV via
  libFLAC's decoder (MD5 checked), same JSON line. It is how `compress_music.py` converts FLAC to Ogg without ffmpeg.
- stdout: one JSON line `{"frames": N, "channels": C, "rate": R, "mean_db": x, "peak_db": y}`. `mean_db` =
  10*log10(mean of s^2 over all samples of all channels / 32768^2), `peak_db` = 20*log10(max|s| / 32768): the same
  definitions as ffmpeg's `volumedetect`, which `normalize_music.py` uses today (match it within 0.05 dB).
- Gapless: call `vorbis_analysis_wrote(&vd, 0)` at the end so the last page's granule = the exact frame count; the
  first sample is sample 0 (no padding). The Python side checks the last page's granule == frames.
- Build script `native\oggenc\build.ps1` (vswhere -> vcvars64, like `..\dhw\native\build.ps1`).
- **Acceptance**: encode 10 stems from the live music folder (WAV made from the FLACs with the dev ffmpeg; include
  quad stems), then decode each OGG with ffmpeg 7.1.1 (the developer's own copy: `DHW_FFMPEG` or `dev_paths.local.json`):
  equal frame counts and start lag 0 (the cross-correlation check in `compress_music.py`). Stats within 0.05 dB of
  `volumedetect`. Size within 10 % of ffmpeg's libvorbis at the same quality. **FLAC**: the same 10 stems with
  `--flac` decode (ffmpeg) to PCM byte-identical to the input WAV, and ffmpeg reports quad for the 4-channel ones.

## C. The public tool: no hard-coded paths, no ffmpeg / wwiser, a double-click launcher

1. `extract_dmc5_music.py`: use `BinBank` (keep the XML path behind a dev-only `--wwiser` option for the comparison
   test); output written by `dhw_oggenc` straight from the rendered PCM (WAV in the work folder, then encode, check,
   delete the WAV): **Ogg** by default, **FLAC** with `--format flac` (no ffmpeg needed any more: `dhw_oggenc --flac`;
   check = decoded frame count equals the WAV's). Store each stem's `mean_db` / `peak_db` in the manifest's `loudness`
   cache (the format `normalize_music.py` already reads), so normalising needs no ffmpeg in either format.
   `compress_music.py` stays: it is how a player who picked "Original" converts to "Compressed" later (front end
   option, 4b), and the dev tool for old FLAC folders; port it to `dhw_oggenc` (no ffmpeg) for that.
2. **Find DMC5**: `HKCU\Software\Valve\Steam\SteamPath` (and `HKLM\SOFTWARE\WOW6432Node\Valve\Steam\InstallPath`)
   -> `steamapps\libraryfolders.vdf` -> the library holding `appmanifest_601150.acf` -> `installdir`. Check that
   `re_chunk_000.pak` is there. If not found, ask for the folder (drag-and-drop into the console window works).
3. **Find Wilds**: walk up from the tool's own folder to a folder with `MonsterHunterWilds.exe`; else Steam app
   2246340 the same way. Output `<Wilds>\reframework\data\DevilHunterWilds\music\`. Refuse an output inside DMC5.
4. **Launcher** `Extract DMC5 Music.bat`: runs `python\python.exe -I extractor\dhw_music.py` (the embeddable Python
   ignores PYTHONPATH and the user's site-packages). `dhw_music.py` is the friendly front end: prints the DMC5 and
   Wilds folders found, the tracks present (with "needs DLC: <pack>" for missing ones; jukebox 17 is never in DMC5:
   don't list it) and what's already extracted, then asks **one** question (the user, 2026-12-13: "an original /
   extract then compress option"), with the sizes for the tracks about to be extracted:
   ```
   How should the music be saved?
     1) Compressed      - Ogg Vorbis, about 210 MB for all 20 tracks (recommended)
     2) Original quality - lossless FLAC, about 860 MB for all 20 tracks
   Choose 1 or 2 [1]:
   ```
   "Original quality" = the PCM exactly as DMC5's own decoder gives it (DMC5 stores its music as Wwise Vorbis, so
   this is the best copy there is); "Compressed" = that, encoded once more as Ogg Vorbis q6 (gapless). Say this in
   one line under the menu and in the README. Then `Extract N tracks? [Y/n]`, progress per track, a summary and
   "Press Enter to close". Errors in plain words.
   4b. When tracks are already extracted as FLAC, also offer `Compress the N tracks saved as Original quality
   (frees about X MB)? [y/N]` (runs the ported `compress_music.py`, verified stems only, FLACs deleted after the
   check). Never the other way (Ogg -> FLAC gains nothing).
   Non-interactive flags still work (`--all-battle`, `--theme`, `--list`, `--dmc5`, `--out`, `--yes`,
   `--format ogg|flac`, with `compressed` / `original` accepted as the same two values).
5. Tools found next to the script: `bin\vgmstream\vgmstream-cli.exe` (+ its DLLs), `bin\dhw_oggenc.exe`. Dev
   fallbacks (the current paths) only when those are missing.
6. **Packaging** `package\make_release.ps1` -> `release\DHW Music Extractor <version>.zip` holding
   `DHW Music Extractor\` = launcher, `README.txt`, `LICENSE.txt`, `THIRD_PARTY.txt`, `extractor\*.py`,
   `python\` (python.org's **embeddable** amd64 zip for the pinned 3.14.x, sha256-checked; 3.14 for the built-in zstd),
   `bin\vgmstream\` (vgmstream-cli r2168 Windows release + its DLLs + COPYING; downloaded from vgmstream's GitHub
   releases, sha256-checked), `bin\dhw_oggenc.exe` (built by B). Nothing of this is committed: the script fetches /
   builds it. Players unzip the folder into the Wilds folder (or anywhere: then it uses Steam to find Wilds).
7. Licences in `THIRD_PARTY.txt`: Python (PSF), vgmstream (ISC-style) + its bundled DLLs (FFmpeg LGPL 2.1 with a
   source link, mpg123 LGPL, libvorbis / libogg BSD, CELT / Speex BSD; check vgmstream's own list), libogg / libvorbis
   / libFLAC (BSD) for dhw_oggenc.

**Acceptance for C**: on this PC, from an unzipped release folder in a scratch location with `--out` to a scratch
folder: all 20 tracks extract, manifests equal the dev extractor's (structure), every stem's Ogg passes the granule
check, the gains (`mix_gain_db`) match today's within 0.1 dB. Both choices: one track as "Original quality" decodes
byte-identical to the dev extractor's FLAC of the same track, and the 4b compress step turns it into Ogg that passes
the same checks. Then the user copies the folder into Wilds and plays
one hunt per kind (a character theme, Vergil's rank-driven Bury the Light, a jukebox track). Size of the zip: 16.5 MB (built 2026-12-14: embeddable Python 12.7 MB + vgmstream 4.6 MB, our
encoder ~1 MB; the first estimate said 25-35).

## Not in scope
- In-game extraction (from the DLL). Possible later: the plugin would need a pak reader, Wwise Vorbis decoding and an
  encoder.
- The Random-type track in `vm` (subtrack 0 only) and the unbaked volume automations: as in the prototype.
