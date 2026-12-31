// The few calls of whisper.cpp that the service needs on a phone, with plain numbers and text only, so that
// Python can make them without knowing how whisper.cpp lays out its settings. The rest it calls directly.
#include <stdlib.h>
#include <string.h>

#include "whisper.h"

#define EXPORT __attribute__((visibility("default")))

typedef bool (*pass_callback)(void);

static pass_callback stop = NULL;

// Asked between the steps of a run. When it says yes, the run ends and answers with a fault.
EXPORT void phone_stop_when(pass_callback asked) { stop = asked; }

static bool stops(void *data) {
    (void) data;
    return stop != NULL && stop();
}

EXPORT struct whisper_context *phone_open(const char *path, bool gpu, int heads) {
    struct whisper_context_params params = whisper_context_default_params();
    params.use_gpu = gpu;
    if (heads != WHISPER_AHEADS_NONE) {
        // The time of each word comes from what the model looks at, which the faster attention does not keep.
        params.flash_attn = false;
        params.dtw_token_timestamps = true;
        params.dtw_aheads_preset = (enum whisper_alignment_heads_preset) heads;
    }
    return whisper_init_from_file_with_params(path, params);
}

EXPORT int phone_heads(bool turbo) { return turbo ? WHISPER_AHEADS_LARGE_V3_TURBO : WHISPER_AHEADS_TINY; }

static bool before_pass(struct whisper_context *ctx, struct whisper_state *state, void *data) {
    (void) ctx;
    (void) state;
    return ((pass_callback) data)();
}

// Like the PC's engine: the likeliest word each time and no second try, because the service itself finds and
// redoes what went wrong.
EXPORT int phone_run(struct whisper_context *ctx, const float *sound, int samples, int threads, const char *language,
                     const char *words, pass_callback on_pass) {
    struct whisper_full_params params = whisper_full_default_params(WHISPER_SAMPLING_GREEDY);
    params.n_threads = threads;
    params.language = language;
    params.no_context = true;
    params.n_max_text_ctx = words == NULL ? 0 : params.n_max_text_ctx;
    params.initial_prompt = words;
    params.carry_initial_prompt = words != NULL;
    params.greedy.best_of = 1;
    params.temperature_inc = 0.0f;
    params.suppress_nst = true;
    params.print_progress = false;
    params.print_realtime = false;
    params.print_timestamps = false;
    params.abort_callback = stops;
    if (on_pass != NULL) {
        params.encoder_begin_callback = before_pass;
        params.encoder_begin_callback_user_data = (void *) on_pass;
    }
    return whisper_full(ctx, params, sound, samples);
}

// The id of a language, or below zero. Only the first 30 seconds count.
EXPORT int phone_language(struct whisper_context *ctx, const float *sound, int samples, int threads) {
    if (whisper_pcm_to_mel(ctx, sound, samples, threads) != 0) {
        return -1;
    }
    return whisper_lang_auto_detect(ctx, 0, threads, NULL);
}

// When a token was said, in hundredths of a second.
EXPORT int64_t phone_token_at(struct whisper_context *ctx, int segment, int token) {
    return whisper_full_get_token_data(ctx, segment, token).t_dtw;
}

EXPORT struct whisper_vad_context *phone_open_voices(const char *path, int threads) {
    struct whisper_vad_context_params params = whisper_vad_default_context_params();
    params.n_threads = threads;
    params.use_gpu = false;
    return whisper_vad_init_from_file_with_params(path, params);
}

static void quiet(enum ggml_log_level level, const char *text, void *data) {
    (void) level;
    (void) text;
    (void) data;
}

// whisper.cpp writes about its work, and may write what was said: nothing of it may reach a phone's log.
EXPORT void phone_quiet(void) { whisper_log_set(quiet, NULL); }
