/* Hand-written config.h for compiling libFLAC 1.4.3 (encoder only, no Ogg container, no asm) with MSVC x64. */
#ifndef DHW_FLAC_CONFIG_H
#define DHW_FLAC_CONFIG_H

#define PACKAGE_VERSION "1.4.3"
#define FLAC__NO_ASM 1
#define FLAC__HAS_OGG 0
#define FLAC__ALIGN_MALLOC_DATA 1
#define FLAC__CPU_X86_64 1
#define HAVE_LROUND 1
#define HAVE_STDINT_H 1
#define HAVE_INTTYPES_H 1
#define ENABLE_64_BIT_WORDS 1

#endif
