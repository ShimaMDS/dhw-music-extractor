# dhw_oggenc: third-party sources

Official Xiph release tarballs, kept in `native\third_party\*-dl\` (gitignored), sha256 checked, extracted by
`build.ps1` into `native\oggenc\build\src\` and compiled straight into `dhw_oggenc.exe` (static CRT, no DLLs).
Only the `config.h` / `ogg\config_types.h` stand-ins in `cfg\` are ours.

| Library | Version | URL | sha256 | Licence |
|---|---|---|---|---|
| libogg | 1.3.5 | https://downloads.xiph.org/releases/ogg/libogg-1.3.5.tar.gz | 0eb4b4b9420a0f51db142ba3f9c64b333f826532dc0f48c6410ae51f4799b664 | BSD 3-clause (Xiph.Org) |
| libvorbis (+ libvorbisenc) | 1.3.7 | https://downloads.xiph.org/releases/vorbis/libvorbis-1.3.7.tar.gz | 0e982409a9c3fc82ee06e08205b1355e5c6aa4c36bca58146ef399621b0ce5ab | BSD 3-clause (Xiph.Org) |
| libFLAC | 1.4.3 | https://downloads.xiph.org/releases/flac/flac-1.4.3.tar.xz | 6c58e69cd22348f441b861092b825e591d0b822e106de6eb0ee4d05d27205b70 | BSD 3-clause (Xiph.Org); the FLAC programs are GPL but only libFLAC (+ `src\share\win_utf8_io`) is used |

The licence texts are inside each tarball (`COPYING`); copies are in `licenses\` at the repo root, which the release
ships (see `THIRD_PARTY.md`). Refresh them when a version here changes.
