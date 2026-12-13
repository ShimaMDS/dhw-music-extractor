/* dhw_oggenc: a small WAV -> Ogg Vorbis / FLAC encoder for the DHW Music Extractor.
 *
 *   dhw_oggenc.exe [--flac | --quality Q] [--stats-only] in.wav [out.ogg|out.flac]
 *
 *   dhw_oggenc.exe --decode in.flac out.wav     (16-bit FLAC -> PCM WAV, MD5 checked; same JSON line on stdout)
 *
 * Input: 16-bit PCM WAV (plain or WAVE_FORMAT_EXTENSIBLE), 1, 2 or 4 channels, any rate. Extra chunks are skipped.
 * Output: Ogg Vorbis (libvorbis VBR, default quality 6 = 0.6) or FLAC (level 5). The first sample is sample 0, and
 * the last Ogg page's granule position is the exact frame count (gapless).
 * stdout on success: one JSON line {"frames","channels","rate","mean_db","peak_db"}; errors go to stderr, exit != 0.
 * Built from libogg 1.3.5, libvorbis 1.3.7 and libFLAC 1.4.3 (BSD licences, see SOURCES.md).
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <math.h>
#include <stdint.h>
#include <wchar.h>

#include <ogg/ogg.h>
#include <vorbis/codec.h>
#include <vorbis/vorbisenc.h>
#include <FLAC/stream_encoder.h>
#include <FLAC/stream_decoder.h>
#include <FLAC/metadata.h>

#define CHUNK_FRAMES 4096

typedef struct {
    FILE    *f;
    uint32_t channels;
    uint32_t rate;
    uint64_t frames;          /* total frames in the data chunk (clamped to the file) */
    uint64_t left;            /* frames not yet read */
} Wav;

typedef struct {
    uint64_t sumsq;           /* sum of s^2 over all samples */
    uint64_t count;           /* number of samples (all channels) */
    int      peak;            /* max |s| */
} Stats;

static void usage(void)
{
    fputs("usage: dhw_oggenc [--flac | --quality Q] [--stats-only] in.wav [out.ogg|out.flac]\n"
          "       dhw_oggenc --decode in.flac out.wav\n"
          "  16-bit PCM WAV, 1, 2 or 4 channels. Default: Ogg Vorbis quality 6.\n", stderr);
}

static uint32_t rd32(const unsigned char *p) { return p[0] | (p[1] << 8) | (p[2] << 16) | ((uint32_t)p[3] << 24); }
static uint16_t rd16(const unsigned char *p) { return (uint16_t)(p[0] | (p[1] << 8)); }

/* ---- WAV ------------------------------------------------------------------------------------------------------ */

static int wav_open(Wav *w, const wchar_t *path)
{
    unsigned char hdr[12], ch[8], fmt[40];
    int have_fmt = 0;
    uint16_t tag = 0, bits = 0;
    int64_t fsize;

    memset(w, 0, sizeof *w);
    w->f = _wfopen(path, L"rb");
    if (!w->f) { fprintf(stderr, "error: cannot open %ls\n", path); return 0; }
    _fseeki64(w->f, 0, SEEK_END);
    fsize = _ftelli64(w->f);
    _fseeki64(w->f, 0, SEEK_SET);

    if (fread(hdr, 1, 12, w->f) != 12 || memcmp(hdr, "RIFF", 4) != 0 || memcmp(hdr + 8, "WAVE", 4) != 0) {
        fprintf(stderr, "error: %ls is not a RIFF/WAVE file\n", path);
        return 0;
    }
    for (;;) {
        uint64_t size;
        int64_t pos;
        if (fread(ch, 1, 8, w->f) != 8) {
            fprintf(stderr, "error: no data chunk in %ls\n", path);
            return 0;
        }
        size = rd32(ch + 4);
        pos = _ftelli64(w->f);
        if (memcmp(ch, "fmt ", 4) == 0) {
            size_t n = size < sizeof fmt ? (size_t)size : sizeof fmt;
            if (size < 16) { fprintf(stderr, "error: fmt chunk too short\n"); return 0; }
            memset(fmt, 0, sizeof fmt);
            if (fread(fmt, 1, n, w->f) != n) { fprintf(stderr, "error: truncated fmt chunk\n"); return 0; }
            tag = rd16(fmt);
            w->channels = rd16(fmt + 2);
            w->rate = rd32(fmt + 4);
            bits = rd16(fmt + 14);
            if (tag == 0xFFFE) {                   /* WAVE_FORMAT_EXTENSIBLE: the real format is the sub-format GUID */
                if (size < 40) { fprintf(stderr, "error: extensible fmt chunk too short\n"); return 0; }
                tag = rd16(fmt + 24);
            }
            have_fmt = 1;
        } else if (memcmp(ch, "data", 4) == 0) {
            int64_t avail = fsize - pos;
            if (!have_fmt) { fprintf(stderr, "error: data chunk before fmt chunk\n"); return 0; }
            if (tag != 1 || bits != 16) {
                fprintf(stderr, "error: only 16-bit integer PCM is supported (format tag %u, %u bits)\n",
                        (unsigned)tag, (unsigned)bits);
                return 0;
            }
            if (w->channels != 1 && w->channels != 2 && w->channels != 4) {
                fprintf(stderr, "error: %u channels not supported (1, 2 or 4)\n", (unsigned)w->channels);
                return 0;
            }
            if (w->rate == 0) { fprintf(stderr, "error: sample rate is 0\n"); return 0; }
            if (size > (uint64_t)avail) size = (uint64_t)avail;   /* streamed WAVs with size 0 / 0xFFFFFFFF, or truncation */
            w->frames = size / (2 * w->channels);
            w->left = w->frames;
            return 1;
        }
        /* skip the chunk (chunks are word aligned) */
        if (_fseeki64(w->f, pos + (int64_t)size + (int64_t)(size & 1), SEEK_SET) != 0) {
            fprintf(stderr, "error: bad chunk size in %ls\n", path);
            return 0;
        }
    }
}

/* Reads up to max frames into out (interleaved int16). Returns frames read, -1 on a short read (corrupt file). */
static long wav_read(Wav *w, int16_t *out, long max)
{
    uint64_t n = w->left < (uint64_t)max ? w->left : (uint64_t)max;
    size_t got;
    if (n == 0) return 0;
    got = fread(out, 2 * w->channels, (size_t)n, w->f);
    if (got != n) return -1;
    w->left -= n;
#ifdef _M_PPC
#error big endian not supported
#endif
    return (long)n;
}

static void stats_add(Stats *s, const int16_t *p, size_t n)
{
    size_t i;
    for (i = 0; i < n; i++) {
        int v = p[i], a = v < 0 ? -v : v;
        s->sumsq += (uint64_t)(v * v);
        if (a > s->peak) s->peak = a;
    }
    s->count += n;
}

/* ---- Ogg Vorbis ----------------------------------------------------------------------------------------------- */

static int write_pages(ogg_stream_state *os, FILE *out, int flush)
{
    ogg_page og;
    for (;;) {
        int r = flush ? ogg_stream_flush(os, &og) : ogg_stream_pageout(os, &og);
        if (r == 0) return 1;
        if (fwrite(og.header, 1, og.header_len, out) != (size_t)og.header_len ||
            fwrite(og.body, 1, og.body_len, out) != (size_t)og.body_len) {
            fprintf(stderr, "error: write failed\n");
            return 0;
        }
    }
}

/* Pulls every ready block through the analysis and writes the finished pages. */
static int drain_vorbis(vorbis_dsp_state *vd, vorbis_block *vb, ogg_stream_state *os, FILE *out)
{
    int r;
    while ((r = vorbis_analysis_blockout(vd, vb)) == 1) {
        ogg_packet op;
        if ((r = vorbis_analysis(vb, NULL)) != 0) { fprintf(stderr, "error: vorbis_analysis failed (%d)\n", r); return 0; }
        if ((r = vorbis_bitrate_addblock(vb)) != 0) { fprintf(stderr, "error: vorbis_bitrate_addblock failed (%d)\n", r); return 0; }
        while ((r = vorbis_bitrate_flushpacket(vd, &op)) == 1) {
            if (ogg_stream_packetin(os, &op) != 0) { fprintf(stderr, "error: ogg_stream_packetin failed\n"); return 0; }
            if (!write_pages(os, out, 0)) return 0;
        }
    }
    if (r < 0) { fprintf(stderr, "error: vorbis_analysis_blockout failed (%d)\n", r); return 0; }
    return 1;
}

static int encode_ogg(Wav *w, const wchar_t *outpath, double quality, Stats *st)
{
    vorbis_info vi;
    vorbis_comment vc;
    vorbis_dsp_state vd;
    vorbis_block vb;
    ogg_stream_state os;
    ogg_packet h0, h1, h2;
    FILE *out = NULL;
    int16_t *buf = NULL;
    int ok = 0, r, have_info = 0, have_dsp = 0, have_block = 0, have_os = 0;
    uint32_t ch = w->channels;

    vorbis_info_init(&vi);
    vorbis_comment_init(&vc);
    have_info = 1;
    if ((r = vorbis_encode_init_vbr(&vi, (long)ch, (long)w->rate, (float)quality)) != 0) {
        fprintf(stderr, "error: vorbis_encode_init_vbr failed (%d): quality %.2f, %u ch, %u Hz\n",
                r, quality, (unsigned)ch, (unsigned)w->rate);
        goto done;
    }
    vorbis_comment_add_tag(&vc, "ENCODER", "dhw_oggenc (libvorbis 1.3.7)");
    if ((r = vorbis_analysis_init(&vd, &vi)) != 0) { fprintf(stderr, "error: vorbis_analysis_init failed (%d)\n", r); goto done; }
    have_dsp = 1;
    if ((r = vorbis_block_init(&vd, &vb)) != 0) { fprintf(stderr, "error: vorbis_block_init failed (%d)\n", r); goto done; }
    have_block = 1;
    if (ogg_stream_init(&os, 0x44484D57 /* "DHMW" */) != 0) { fprintf(stderr, "error: ogg_stream_init failed\n"); goto done; }
    have_os = 1;

    out = _wfopen(outpath, L"wb");
    if (!out) { fprintf(stderr, "error: cannot create %ls\n", outpath); goto done; }

    if ((r = vorbis_analysis_headerout(&vd, &vc, &h0, &h1, &h2)) != 0) {
        fprintf(stderr, "error: vorbis_analysis_headerout failed (%d)\n", r);
        goto done;
    }
    if (ogg_stream_packetin(&os, &h0) != 0 || ogg_stream_packetin(&os, &h1) != 0 || ogg_stream_packetin(&os, &h2) != 0) {
        fprintf(stderr, "error: ogg_stream_packetin (headers) failed\n");
        goto done;
    }
    if (!write_pages(&os, out, 1)) goto done;           /* the audio starts on a fresh page */

    buf = (int16_t *)malloc((size_t)CHUNK_FRAMES * ch * sizeof(int16_t));
    if (!buf) { fprintf(stderr, "error: out of memory\n"); goto done; }
    for (;;) {
        long n = wav_read(w, buf, CHUNK_FRAMES), i;
        float **pcm;
        uint32_t c;
        if (n < 0) { fprintf(stderr, "error: unexpected end of the WAV data\n"); goto done; }
        if (n == 0) break;
        stats_add(st, buf, (size_t)n * ch);
        pcm = vorbis_analysis_buffer(&vd, (int)n);
        if (!pcm) { fprintf(stderr, "error: vorbis_analysis_buffer failed\n"); goto done; }
        for (i = 0; i < n; i++)
            for (c = 0; c < ch; c++)
                pcm[c][i] = buf[i * ch + c] / 32768.0f;
        if ((r = vorbis_analysis_wrote(&vd, (int)n)) != 0) { fprintf(stderr, "error: vorbis_analysis_wrote failed (%d)\n", r); goto done; }
        if (!drain_vorbis(&vd, &vb, &os, out)) goto done;
    }
    /* end of stream: tells libvorbis the exact length, so the last page's granule = the frame count */
    if ((r = vorbis_analysis_wrote(&vd, 0)) != 0) { fprintf(stderr, "error: vorbis_analysis_wrote(0) failed (%d)\n", r); goto done; }
    if (!drain_vorbis(&vd, &vb, &os, out)) goto done;
    if (!write_pages(&os, out, 1)) goto done;
    ok = 1;
done:
    free(buf);
    if (out && fclose(out) != 0) { fprintf(stderr, "error: closing %ls failed\n", outpath); ok = 0; }
    if (have_os) ogg_stream_clear(&os);
    if (have_block) vorbis_block_clear(&vb);
    if (have_dsp) vorbis_dsp_clear(&vd);
    vorbis_comment_clear(&vc);
    if (have_info) vorbis_info_clear(&vi);
    if (!ok && out) _wremove(outpath);
    return ok;
}

/* ---- FLAC ----------------------------------------------------------------------------------------------------- */

static int encode_flac(Wav *w, const wchar_t *outpath, Stats *st)
{
    FLAC__StreamEncoder *enc = NULL;
    FLAC__StreamMetadata *meta[1];
    unsigned nmeta = 0;
    FILE *out = NULL;
    int16_t *buf = NULL;
    FLAC__int32 *ibuf = NULL;
    int ok = 0;
    uint32_t ch = w->channels;
    FLAC__StreamEncoderInitStatus is;

    meta[0] = NULL;
    enc = FLAC__stream_encoder_new();
    if (!enc) { fprintf(stderr, "error: FLAC__stream_encoder_new failed\n"); goto done; }
    if (!FLAC__stream_encoder_set_verify(enc, false) ||
        !FLAC__stream_encoder_set_compression_level(enc, 5) ||
        !FLAC__stream_encoder_set_channels(enc, ch) ||
        !FLAC__stream_encoder_set_bits_per_sample(enc, 16) ||
        !FLAC__stream_encoder_set_sample_rate(enc, w->rate) ||
        !FLAC__stream_encoder_set_total_samples_estimate(enc, w->frames)) {
        fprintf(stderr, "error: FLAC encoder setup failed (%s)\n",
                FLAC__StreamEncoderStateString[FLAC__stream_encoder_get_state(enc)]);
        goto done;
    }
    if (ch == 4) {
        /* FL FR BL BR = 0x0001 | 0x0002 | 0x0010 | 0x0020, so decoders read quad rather than "4.0" */
        FLAC__StreamMetadata_VorbisComment_Entry e;
        meta[0] = FLAC__metadata_object_new(FLAC__METADATA_TYPE_VORBIS_COMMENT);
        if (!meta[0]) { fprintf(stderr, "error: out of memory (metadata)\n"); goto done; }
        e.entry = (FLAC__byte *)"WAVEFORMATEXTENSIBLE_CHANNEL_MASK=0x0033";
        e.length = (FLAC__uint32)strlen((const char *)e.entry);
        if (!FLAC__metadata_object_vorbiscomment_append_comment(meta[0], e, true)) {
            fprintf(stderr, "error: cannot add the channel mask comment\n");
            goto done;
        }
        nmeta = 1;
        if (!FLAC__stream_encoder_set_metadata(enc, meta, nmeta)) {
            fprintf(stderr, "error: FLAC__stream_encoder_set_metadata failed\n");
            goto done;
        }
    }
    out = _wfopen(outpath, L"w+b");
    if (!out) { fprintf(stderr, "error: cannot create %ls\n", outpath); goto done; }
    is = FLAC__stream_encoder_init_FILE(enc, out, NULL, NULL);
    if (is != FLAC__STREAM_ENCODER_INIT_STATUS_OK) {
        fprintf(stderr, "error: FLAC init failed: %s\n", FLAC__StreamEncoderInitStatusString[is]);
        goto done;                      /* init failed: the encoder did not take over the FILE */
    }
    buf = (int16_t *)malloc((size_t)CHUNK_FRAMES * ch * sizeof(int16_t));
    ibuf = (FLAC__int32 *)malloc((size_t)CHUNK_FRAMES * ch * sizeof(FLAC__int32));
    if (!buf || !ibuf) { fprintf(stderr, "error: out of memory\n"); goto done_init; }
    for (;;) {
        long n = wav_read(w, buf, CHUNK_FRAMES);
        size_t i;
        if (n < 0) { fprintf(stderr, "error: unexpected end of the WAV data\n"); goto done_init; }
        if (n == 0) break;
        stats_add(st, buf, (size_t)n * ch);
        for (i = 0; i < (size_t)n * ch; i++) ibuf[i] = buf[i];
        if (!FLAC__stream_encoder_process_interleaved(enc, ibuf, (unsigned)n)) {
            fprintf(stderr, "error: FLAC encode failed (%s)\n",
                    FLAC__StreamEncoderStateString[FLAC__stream_encoder_get_state(enc)]);
            goto done_init;
        }
    }
    ok = 1;
done_init:
    /* finish() writes the last frame, the final STREAMINFO (MD5, length) and closes the FILE */
    if (!FLAC__stream_encoder_finish(enc)) {
        fprintf(stderr, "error: FLAC finish failed (%s)\n",
                FLAC__StreamEncoderStateString[FLAC__stream_encoder_get_state(enc)]);
        ok = 0;
    }
    out = NULL;                         /* closed by finish() */
done:
    free(buf);
    free(ibuf);
    if (out) fclose(out);
    if (enc) FLAC__stream_encoder_delete(enc);
    if (meta[0]) FLAC__metadata_object_delete(meta[0]);
    if (!ok) _wremove(outpath);
    return ok;
}

/* ---- FLAC -> WAV (--decode) ----------------------------------------------------------------------------------- */

typedef struct {
    FILE    *wav;
    uint32_t channels, rate, bps;
    uint64_t frames;
    int      have_info, bad;
    int16_t *buf;
    size_t   cap;                  /* frames the buffer holds */
    Stats   *st;
} Dec;

static void put32(unsigned char *p, uint32_t v) { p[0] = (unsigned char)v; p[1] = (unsigned char)(v >> 8); p[2] = (unsigned char)(v >> 16); p[3] = (unsigned char)(v >> 24); }
static void put16(unsigned char *p, uint16_t v) { p[0] = (unsigned char)v; p[1] = (unsigned char)(v >> 8); }

/* 44-byte PCM header; the sizes are patched at the end (the real length is only known then). */
static void wav_header(unsigned char *h, uint32_t ch, uint32_t rate, uint64_t frames)
{
    uint64_t data = frames * ch * 2;
    uint32_t d32 = data > 0xFFFFFFF0u ? 0xFFFFFFF0u : (uint32_t)data;
    memcpy(h, "RIFF", 4); put32(h + 4, d32 + 36); memcpy(h + 8, "WAVEfmt ", 8);
    put32(h + 16, 16); put16(h + 20, 1); put16(h + 22, (uint16_t)ch); put32(h + 24, rate);
    put32(h + 28, rate * ch * 2); put16(h + 32, (uint16_t)(ch * 2)); put16(h + 34, 16);
    memcpy(h + 36, "data", 4); put32(h + 40, d32);
}

static void dec_meta(const FLAC__StreamDecoder *d, const FLAC__StreamMetadata *m, void *cd)
{
    Dec *c = (Dec *)cd;
    unsigned char h[44];
    (void)d;
    if (m->type != FLAC__METADATA_TYPE_STREAMINFO || c->have_info) return;
    c->channels = m->data.stream_info.channels;
    c->rate = m->data.stream_info.sample_rate;
    c->bps = m->data.stream_info.bits_per_sample;
    if (c->bps != 16 || (c->channels != 1 && c->channels != 2 && c->channels != 4)) {
        fprintf(stderr, "error: only 16-bit FLAC with 1, 2 or 4 channels is supported (%u bits, %u ch)\n",
                c->bps, c->channels);
        c->bad = 1;
        return;
    }
    wav_header(h, c->channels, c->rate, 0);
    if (fwrite(h, 1, 44, c->wav) != 44) { fprintf(stderr, "error: write failed\n"); c->bad = 1; return; }
    c->have_info = 1;
}

static FLAC__StreamDecoderWriteStatus dec_write(const FLAC__StreamDecoder *d, const FLAC__Frame *fr,
                                                const FLAC__int32 *const buffer[], void *cd)
{
    Dec *c = (Dec *)cd;
    unsigned n = fr->header.blocksize, i, k;
    (void)d;
    if (!c->have_info || c->bad) return FLAC__STREAM_DECODER_WRITE_STATUS_ABORT;
    if (n > c->cap) {
        free(c->buf);
        c->buf = (int16_t *)malloc((size_t)n * c->channels * sizeof(int16_t));
        c->cap = n;
        if (!c->buf) { c->bad = 1; return FLAC__STREAM_DECODER_WRITE_STATUS_ABORT; }
    }
    for (i = 0; i < n; i++)
        for (k = 0; k < c->channels; k++)
            c->buf[(size_t)i * c->channels + k] = (int16_t)buffer[k][i];
    stats_add(c->st, c->buf, (size_t)n * c->channels);
    if (fwrite(c->buf, 2 * c->channels, n, c->wav) != n) {
        fprintf(stderr, "error: write failed\n");
        c->bad = 1;
        return FLAC__STREAM_DECODER_WRITE_STATUS_ABORT;
    }
    c->frames += n;
    return FLAC__STREAM_DECODER_WRITE_STATUS_CONTINUE;
}

static void dec_error(const FLAC__StreamDecoder *d, FLAC__StreamDecoderErrorStatus s, void *cd)
{
    (void)d;
    fprintf(stderr, "error: FLAC decode: %s\n", FLAC__StreamDecoderErrorStatusString[s]);
    ((Dec *)cd)->bad = 1;
}

/* Decodes a 16-bit FLAC to a plain PCM WAV (FLAC's MD5 is checked). Fills the stats; returns 1 on success. */
static int decode_flac(const wchar_t *inpath, const wchar_t *outpath, Stats *st, uint64_t *frames, uint32_t *ch,
                       uint32_t *rate)
{
    FLAC__StreamDecoder *dec = FLAC__stream_decoder_new();
    FILE *in = NULL;
    Dec c;
    int ok = 0, inited = 0;

    memset(&c, 0, sizeof c);
    c.st = st;
    if (!dec) { fprintf(stderr, "error: FLAC__stream_decoder_new failed\n"); return 0; }
    in = _wfopen(inpath, L"rb");
    if (!in) { fprintf(stderr, "error: cannot open %ls\n", inpath); goto done; }
    c.wav = _wfopen(outpath, L"wb");
    if (!c.wav) { fprintf(stderr, "error: cannot create %ls\n", outpath); goto done; }
    FLAC__stream_decoder_set_md5_checking(dec, true);
    if (FLAC__stream_decoder_init_FILE(dec, in, dec_write, dec_meta, dec_error, &c) != FLAC__STREAM_DECODER_INIT_STATUS_OK) {
        fprintf(stderr, "error: %ls is not a FLAC file\n", inpath);
        goto done;
    }
    in = NULL;                              /* the decoder owns (and closes) the FILE now */
    inited = 1;
    if (!FLAC__stream_decoder_process_until_end_of_stream(dec) || c.bad || !c.have_info) {
        if (!c.bad) fprintf(stderr, "error: cannot decode %ls\n", inpath);
        goto done;
    }
    if (!FLAC__stream_decoder_finish(dec)) { fprintf(stderr, "error: FLAC MD5 check failed for %ls\n", inpath); inited = 0; goto done; }
    inited = 0;
    if (c.frames == 0) { fprintf(stderr, "error: %ls has no audio\n", inpath); goto done; }
    {   /* patch the sizes */
        unsigned char h[44];
        wav_header(h, c.channels, c.rate, c.frames);
        if (fseek(c.wav, 0, SEEK_SET) != 0 || fwrite(h, 1, 44, c.wav) != 44) { fprintf(stderr, "error: write failed\n"); goto done; }
    }
    if (fclose(c.wav) != 0) { c.wav = NULL; fprintf(stderr, "error: closing %ls failed\n", outpath); goto done; }
    c.wav = NULL;
    *frames = c.frames; *ch = c.channels; *rate = c.rate;
    ok = 1;
done:
    if (inited) FLAC__stream_decoder_finish(dec);
    FLAC__stream_decoder_delete(dec);
    if (in) fclose(in);
    if (c.wav) fclose(c.wav);
    free(c.buf);
    if (!ok) _wremove(outpath);
    return ok;
}

/* ---- main ----------------------------------------------------------------------------------------------------- */

static void default_out(const wchar_t *in, const wchar_t *ext, wchar_t *dst, size_t cap)
{
    const wchar_t *dot = wcsrchr(in, L'.');
    const wchar_t *sep = wcsrchr(in, L'\\');
    const wchar_t *sep2 = wcsrchr(in, L'/');
    size_t base;
    if (sep2 && (!sep || sep2 > sep)) sep = sep2;
    base = (dot && (!sep || dot > sep)) ? (size_t)(dot - in) : wcslen(in);
    if (base + wcslen(ext) + 1 > cap) base = cap - wcslen(ext) - 1;
    wcsncpy(dst, in, base);
    wcscpy(dst + base, ext);
}

static double db(double ratio) { return 10.0 * log10(ratio); }

int wmain(int argc, wchar_t **argv)
{
    int flac = 0, stats_only = 0, decode = 0, i, npos = 0, ok;
    double quality = 6.0;
    const wchar_t *pos[2] = { NULL, NULL };
    wchar_t outbuf[4096];
    const wchar_t *outpath;
    Wav w;
    Stats st;
    double mean_db, peak_db;

    for (i = 1; i < argc; i++) {
        if (wcscmp(argv[i], L"--flac") == 0) flac = 1;
        else if (wcscmp(argv[i], L"--stats-only") == 0) stats_only = 1;
        else if (wcscmp(argv[i], L"--decode") == 0) decode = 1;
        else if (wcscmp(argv[i], L"--quality") == 0) {
            wchar_t *end;
            if (i + 1 >= argc) { usage(); return 2; }
            quality = wcstod(argv[++i], &end);
            if (*end || quality < -1.0 || quality > 10.0) {
                fprintf(stderr, "error: --quality must be a number from -1 to 10\n");
                return 2;
            }
        }
        else if (argv[i][0] == L'-' && argv[i][1] == L'-') { fprintf(stderr, "error: unknown option %ls\n", argv[i]); usage(); return 2; }
        else if (npos < 2) pos[npos++] = argv[i];
        else { usage(); return 2; }
    }
    if (npos < 1) { usage(); return 2; }
    if (stats_only && npos > 1) { fprintf(stderr, "error: --stats-only takes no output file\n"); return 2; }

    memset(&st, 0, sizeof st);
    if (decode) {
        uint64_t fr = 0;
        uint32_t dch = 0, drate = 0;
        if (npos != 2 || flac || stats_only) { fprintf(stderr, "error: --decode takes in.flac out.wav and no other mode\n"); return 2; }
        if (!decode_flac(pos[0], pos[1], &st, &fr, &dch, &drate)) return 1;
        mean_db = st.sumsq ? db((double)st.sumsq / (double)st.count / (32768.0 * 32768.0)) : -91.0;
        peak_db = st.peak ? 20.0 * log10(st.peak / 32768.0) : -91.0;
        printf("{\"frames\": %llu, \"channels\": %u, \"rate\": %u, \"mean_db\": %.3f, \"peak_db\": %.3f}\n",
               (unsigned long long)fr, (unsigned)dch, (unsigned)drate, mean_db, peak_db);
        fflush(stdout);
        return 0;
    }
    if (!wav_open(&w, pos[0])) return 1;
    if (w.frames == 0) { fprintf(stderr, "error: %ls has no audio\n", pos[0]); fclose(w.f); return 1; }

    outpath = pos[1];
    if (!stats_only && !outpath) {
        default_out(pos[0], flac ? L".flac" : L".ogg", outbuf, sizeof outbuf / sizeof outbuf[0]);
        outpath = outbuf;
    }

    if (stats_only) {
        int16_t *buf = (int16_t *)malloc((size_t)CHUNK_FRAMES * w.channels * sizeof(int16_t));
        long n;
        ok = buf != NULL;
        if (!ok) fprintf(stderr, "error: out of memory\n");
        while (ok && (n = wav_read(&w, buf, CHUNK_FRAMES)) != 0) {
            if (n < 0) { fprintf(stderr, "error: unexpected end of the WAV data\n"); ok = 0; break; }
            stats_add(&st, buf, (size_t)n * w.channels);
        }
        free(buf);
    } else if (flac) {
        ok = encode_flac(&w, outpath, &st);
    } else {
        ok = encode_ogg(&w, outpath, quality / 10.0, &st);
    }
    fclose(w.f);
    if (!ok) return 1;

    mean_db = st.sumsq ? db((double)st.sumsq / (double)st.count / (32768.0 * 32768.0)) : -91.0;
    peak_db = st.peak ? 20.0 * log10(st.peak / 32768.0) : -91.0;
    printf("{\"frames\": %llu, \"channels\": %u, \"rate\": %u, \"mean_db\": %.3f, \"peak_db\": %.3f}\n",
           (unsigned long long)w.frames, (unsigned)w.channels, (unsigned)w.rate, mean_db, peak_db);
    fflush(stdout);
    return 0;
}
