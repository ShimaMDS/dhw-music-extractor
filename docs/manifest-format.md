# The `dhw-music-1` manifest (the contract between this tool and DHW's `music.lua`)

One folder per track: `<music dir>\<track id>\manifest.json` + `audio\<segment id>_<n>.(ogg|flac|wav)`. The mod
finds tracks by globbing `DevilHunterWilds\music\*\manifest.json`; a manifest needs `nodes` and `states` tables to
be listed. Any change to the fields below must keep `music.lua` working (or bump `format` and teach the mod both).

Top level:
- `format`: `"dhw-music-1"`. `theme` (= folder id), `title`, `character` (DMC5's battle-track text, e.g.
  `"Devil May Cry 3 / credits"`; the mod derives the game tag from it), `title_confidence`, `jukebox` (number, DLC
  tracks).
- `type`: `"dynamic"` (rank-driven: the character themes, incl. Vergil's Bury the Light `vm`) or `"straight"` (intro + loop).
- `straight`: {`playlist`, `intro` [segment ids], `loop` [segment ids]} for straight tracks.
- `source`: bank, event, switch ids. `rank_names` (index = DMC5 rank, 0 = E / none). `rtpc` (BGM_SRANK_PARAM).
- `states`: {`pre_combat`, `outro`, `off`, `silence`, `combat_by_rank` {SR_E..SR_SSS: node id}}.
- `switch`: {`meter` (tempo, beats per bar, grid), `props` (Volume dB), `rules` [...]}.
- `riser`: {`on_by_rank`, `off`, `meter`, `props`, `rules`} (dynamic themes).
- `nodes`: {id: playlist {`volume_db`, `items` tree, `rules`, `rtpc`, `state_props`} | segment {`duration_ms`,
  `entry_ms`, `exit_ms`, `cues_ms`, `volume_db`, `meter`, `stems` [{`file`, `volume_db`, `rtpc` [{`param`,
  `curve_gain` [[x, gain, interp]...]}], `loop_prop`, `sources`, `clips`, `automation`, `codec`?}]}}.
- Rules keep Wwise's fields: `src` / `dst` ids (-1 = any), `src_sync`, `fade_out` / `fade_in` {`time_ms`, `curve`,
  `offset_ms`}, `dst_entry`, `jump_to_item`, `transition_segment`, `play_post_exit` / `play_pre_entry`.
- `notes`: what the extractor couldn't represent (e.g. unbaked clip automation).
- `loudness`: {stem file: [mean_db, peak_db]} (cache), and `mix_gain_db`: the track's makeup gain (dB), which
  `music.lua` applies to every stem (DMC5's stems lack its bus gains). Written by the extractor in the manifest's one
  write (`normalize_music.py` computes it, and can recompute it later). A manifest without `mix_gain_db` is not
  "finished" to the extractor.
- `renderer`: version of the stem renderer (absent = 1). 2 (tool 0.1.2) mixes overlapping clips; 1 let a later clip
  overwrite an earlier one. The extractor offers a redo of an older track only if its `clips` overlap. `music.lua`
  does not read it (unknown keys are ignored).

Audio: one stem per track per segment, on the segment's own timeline (0 = segment start, length = segment duration),
clips placed with play-at / trims / loops, faded, and added together with int16 saturation where they overlap. 48 kHz,
2 or 4 channels (4 = quad FL FR RL RR; the plugin downmixes). Ogg stems must be gapless: exact length (last page
granule) and first sample at 0.

Writing: the extractor fills `<music dir>\.<id>.partial\` (the manifest only as `manifest.json.tmp`, which the mod does
not list) and swaps it in at the end, so a failed redo leaves the earlier track as it was.

Full derivation (how each field is read from the Wwise bank): the dev repo's `docs\b4-dmc5-music-research.md`,
section 5.
