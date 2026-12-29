DHW Music Extractor
===================

Extracts Devil May Cry 5's battle music from YOUR OWN copy of DMC5 for the Monster Hunter Wilds mod
"Devil Hunter - Wilds". Nothing from DMC5 is included in this download, and the tool only reads your DMC5 folder:
it never writes there.

You need
  - Devil May Cry 5 installed (Steam). The battle-track DLC packs add more tracks; you get whatever you own.
  - Monster Hunter Wilds with the mod Devil Hunter - Wilds.
  - About 970 MB free for all 21 tracks as Original quality; Compressed needs about a quarter of that.

How to use
  1. Unzip the "DHW Music Extractor" folder into your Monster Hunter Wilds folder (next to
     MonsterHunterWilds.exe). It also works from anywhere else: the tool then finds Wilds through Steam.
  2. Double-click "Extract DMC5 Music.bat".
  3. It shows the folders it found and which tracks your DMC5 has. If it cannot find DMC5, drag the DMC5 folder
     (the one holding re_chunk_000.pak) into the window and press Enter.
  4. Choose how to save the music:
       1) Compressed       - Ogg Vorbis, about a quarter of the size (recommended)
       2) Original quality - lossless FLAC, about 970 MB for all 21 tracks
     "Original quality" is exactly what DMC5 itself plays (DMC5 stores its music as Wwise Vorbis, so this is the
     best copy there is). "Compressed" is that, encoded once more as Ogg Vorbis (gapless): you are very unlikely
     to hear the difference. The tool shows the size for your tracks before it starts.
  5. Press Enter to confirm. It takes a few minutes. The music goes to
     <Wilds>\reframework\data\DevilHunterWilds\music\ and the mod picks it up next time you start the game.

Later
  - Run it again any time: finished tracks are skipped. Bought a DLC pack? Run it again to add those tracks.
  - New version of this tool? Run it again: a track an older version got wrong is offered again. Version 0.1.2
    fixes crossfades in Bury the Light (rank-driven), where the music dropped out for a moment. Version 0.1.3 only
    corrects four track names: no need to extract anything again.
  - Tracks saved as Original quality can be converted to Compressed afterwards: the tool offers it when it finds
    them (it frees about three quarters of their space).
  - To redo a track, close Monster Hunter Wilds first. The earlier copy stays until the new one is complete.

If something is missing
  - Devil Trigger, Subhuman or Crimson Cloud: DMC5's files are incomplete, or a DMC5 music mod may have replaced
    them. In Steam: Devil May Cry 5 > Properties > Installed Files > "Verify integrity of game files", or remove
    the mod, then run the tool again.
  - Bury the Light: DMC5's latest update file (re_chunk_000.pak.patch_005.pak) is missing. Verify the game files.

Options (for the command line)
  "Extract DMC5 Music.bat" --list                list the tracks and exit
  --theme ID   --all-battle   --format ogg|flac   --yes   --no-pause   --dmc5 FOLDER   --out FOLDER
  --compress-original   --force (redo finished tracks)

If something goes wrong, the window says what and why in plain words, and the same text is saved as
extract-log.txt in the music folder: send that file when you ask for help. Nothing is changed in DMC5 or Wilds
except the music folder above.

Licences: see LICENSE.txt (this tool), THIRD_PARTY.txt (what is bundled) and the licenses folder.
Devil May Cry 5 and its music belong to Capcom.
