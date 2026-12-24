/**
 * The settings of a speech model that is far quicker than the app's own, and less exact. The computers of GitHub are
 * too slow to show the newest words with the app's own model, so what depends on time is tested with this one.
 */
export const SMALL_MODEL = {
  openvino_model: 'OpenVINO/whisper-base-int8-ov',
  openvino_model_revision: '0606293f0511136ada21755a265492f623a934b8',
}
