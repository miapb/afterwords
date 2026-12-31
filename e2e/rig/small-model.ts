/**
 * The settings of a speech model that is far quicker than the app's own, and less exact. The computers of GitHub are
 * too slow to show the newest words with the app's own model, so what depends on time is tested with this one.
 */
export const SMALL_MODEL = {
  openvino_model: 'OpenVINO/whisper-tiny-int8-ov',
  openvino_model_revision: 'a850762d97243dee30f46ca309720541af619ab0',
}

/**
 * A small model for the program that writes summaries on this PC (Qwen3 0.6B by Alibaba, Apache 2.0). It says little
 * of use, but it ends its answers. The app's own is 10 GB.
 */
export const SMALL_SUMMARY_MODEL = {
  url: 'https://huggingface.co/unsloth/Qwen3-0.6B-GGUF/resolve/50968a4468ef4233ed78cd7c3de230dd1d61a56b/Qwen3-0.6B-Q4_K_S.gguf',
  sha256: '3e5495288a45c7891d32afeb4e7a1ed58a9a22fab83f8903b561204a89aae363',
  file: 'small-summary-model.gguf',
}
