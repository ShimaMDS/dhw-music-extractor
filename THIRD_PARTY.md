# Third-party software

What the public release (`DHW Music Extractor <version>.zip`) bundles, and what the development repo only uses.
The licence texts are in the `licenses\` folder, apart from Python's and vgmstream's, which sit next to their files.

## Bundled in the release

| What | Used for | Licence | Text |
| --- | --- | --- | --- |
| Python 3.14.11 embeddable package (python.org) | Runs the tool (`python\`) | PSF License, with the notices of what Python itself includes | `python\LICENSE.txt` |
| vgmstream-cli r2168 (https://github.com/vgmstream/vgmstream) | Decodes DMC5's WEM (Wwise Vorbis) audio (`bin\vgmstream\`) | ISC-style | `bin\vgmstream\COPYING` |
| FFmpeg n9.0.2, vgmstream's trimmed build (`avcodec-vgmstream-63.dll`, `avformat-vgmstream-63.dll`, `avutil-vgmstream-61.dll`, `swresample-vgmstream-7.dll`) | Audio codecs inside vgmstream | LGPL 2.1 or later | `licenses\ffmpeg-9.0.2.COPYING.LGPLv2.1.txt` |
| libopus 1.6.1 (Xiph.Org and others), built into `avcodec-vgmstream-63.dll` | Opus decoding | BSD-3-Clause | `licenses\opus-1.6.1-COPYING.txt` |
| mpg123 1.33.7 (`libmpg123-0.dll`) | MP3 decoding inside vgmstream | LGPL 2.1 | `licenses\mpg123-1.33.7-COPYING.txt` |
| libvorbis 1.3.7 with libogg 1.3.5 (`libvorbis.dll`), Xiph.Org | Vorbis decoding inside vgmstream | BSD-3-Clause | `licenses\libvorbis-1.3.7.COPYING.txt`, `licenses\libogg-1.3.5.COPYING.txt` |
| libcelt 0.6.1 and 0.11.0 (`libcelt-0061.dll`, `libcelt-0110.dll`), Xiph.Org and others | CELT decoding inside vgmstream | BSD-style | `licenses\celt-0.6.1.COPYING.txt`, `licenses\celt-0.11.0.COPYING.txt` |
| libspeex 1.2.1 (`libspeex-1.dll`), Xiph.Org and others | Speex decoding inside vgmstream | BSD-3-Clause | `licenses\speex-1.2.1.COPYING.txt` |
| libogg 1.3.5, libvorbis 1.3.7, libFLAC 1.4.3 (Xiph.Org), statically linked into `bin\dhw_oggenc.exe` | Our encoder: Ogg Vorbis and FLAC output | BSD-3-Clause | `licenses\libogg-1.3.5.COPYING.txt`, `licenses\libvorbis-1.3.7.COPYING.txt`, `licenses\libFLAC-1.4.3.COPYING.Xiph.txt` |

The FFmpeg and mpg123 libraries are the unmodified DLLs from vgmstream's release, so you can replace them with your own
builds. Their source: FFmpeg https://github.com/FFmpeg/FFmpeg (tag `n9.0.2`; the build options are stored in the DLLs),
mpg123 https://www.mpg123.de/ (version 1.33.7). vgmstream's `doc/BUILD.md` says how these DLLs are made.
The other texts in `licenses\` are the copies vgmstream ships in its own source tree (`ext_libs/licenses`, tag r2168).

## Development only (never shipped)

| What | Used for | Licence |
| --- | --- | --- |
| wwiser (bnnm, https://github.com/bnnm/wwiser) | Prototype: dumped DMC5's Wwise banks to XML; the format reference for our own bank reader (format only, no code copied) | no licence file; not bundled |
| wwiser-utils DMC5 name list (bnnm) | Research: names of DMC5's Wwise events / states | not bundled |
| ffmpeg | Prototype: WAV -> FLAC / Ogg, loudness; test oracle for the encoder | LGPL / GPL by build; not bundled |

Devil May Cry 5 and its music are Capcom's. The tool reads the player's own install; nothing from DMC5 is shipped.
