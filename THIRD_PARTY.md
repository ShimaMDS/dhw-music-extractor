# Third-party software

What the public release (`DHW Music Extractor <version>.zip`) bundles, and what the development repo only uses.

## Bundled in the release

| What | Used for | Licence |
| --- | --- | --- |
| Python 3.14 embeddable package (python.org) | Runs the tool (`python\`) | PSF License (`python\LICENSE.txt`) |
| vgmstream-cli r2168 (https://github.com/vgmstream/vgmstream) | Decodes DMC5's WEM (Wwise Vorbis) audio (`bin\vgmstream\`) | ISC-style (`bin\vgmstream\COPYING`) |
| libavcodec / libavformat / libavutil / libswresample (FFmpeg, vgmstream's trimmed build: `avcodec-vgmstream-63.dll`, `avformat-vgmstream-63.dll`, `avutil-vgmstream-61.dll`, `swresample-vgmstream-7.dll`) | Audio codecs inside vgmstream | LGPL 2.1 or later. Source: https://ffmpeg.org/ and https://github.com/vgmstream/vgmstream (its `ext_libs` / build scripts show the exact configuration) |
| mpg123 (`libmpg123-0.dll`) | MP3 decoding inside vgmstream | LGPL 2.1 (https://www.mpg123.de/) |
| libvorbis (`libvorbis.dll`), Xiph.Org | Vorbis decoding inside vgmstream | BSD-3-Clause |
| libcelt (`libcelt-0061.dll`, `libcelt-0110.dll`), Xiph.Org | CELT decoding inside vgmstream | BSD-2-Clause |
| libspeex (`libspeex-1.dll`), Xiph.Org | Speex decoding inside vgmstream | BSD-3-Clause |
| libogg 1.3.5, libvorbis 1.3.7, libFLAC 1.4.3 (Xiph.Org), statically linked into `bin\dhw_oggenc.exe` | Our encoder: Ogg Vorbis and FLAC output | BSD-3-Clause (copyright texts in `native\oggenc\`) |

vgmstream's own list of its dependencies and their licences is in its README / USAGE (shipped in `bin\vgmstream\`).
The LGPL libraries are used as unmodified, separate DLLs, so you can replace them with your own builds.

## Development only (never shipped)

| What | Used for | Licence |
| --- | --- | --- |
| wwiser (bnnm, https://github.com/bnnm/wwiser) | Prototype: dumped DMC5's Wwise banks to XML; the format reference for our own bank reader (format only, no code copied) | no licence file; not bundled |
| wwiser-utils DMC5 name list (bnnm) | Research: names of DMC5's Wwise events / states | not bundled |
| ffmpeg | Prototype: WAV -> FLAC / Ogg, loudness; test oracle for the encoder | LGPL / GPL by build; not bundled |

Devil May Cry 5 and its music are Capcom's. The tool reads the player's own install; nothing from DMC5 is shipped.
