//! What the phone does for the service. `engine/app/phone_app.py` calls it.

use std::path::PathBuf;
use std::time::Duration;

use pyo3::exceptions::{PyConnectionError, PyOSError, PyTimeoutError};
use pyo3::prelude::*;
use pyo3::types::{PyBytes, PyDict};
use tauri::AppHandle;
use tauri_plugin_recorder::work::{self, Kind};
use web::Fault;

use crate::download::Download;
use crate::keys::Keys;

type Reply<'py> = (u16, Vec<(String, String)>, Bound<'py, PyBytes>);

#[pyclass(frozen)]
pub struct Phone {
    pub app: AppHandle,
    pub models: PathBuf,
    pub keys: Keys,
    pub download: &'static Download,
}

fn fault(error: impl ToString) -> PyErr {
    PyOSError::new_err(error.to_string())
}

fn json(value: impl serde::Serialize) -> PyResult<String> {
    serde_json::to_string(&value).map_err(fault)
}

// Each of these lets the rest of the service go on while it waits for the phone.
#[pymethods]
impl Phone {
    fn recordings_dir(&self) -> PathBuf {
        work::recordings().dir().to_owned()
    }

    fn recorder_start(&self, py: Python<'_>) -> PyResult<String> {
        py.detach(|| work::start(&self.app)).map_err(fault)
    }

    fn recorder_resume(&self, py: Python<'_>) -> PyResult<()> {
        py.detach(|| work::resume(&self.app)).map_err(fault)
    }

    fn recorder_stop(&self, py: Python<'_>) -> PyResult<String> {
        json(py.detach(|| work::stop(&self.app)).map_err(fault)?)
    }

    fn recorder_status(&self) -> PyResult<String> {
        json(work::recordings().status())
    }

    fn recorder_list(&self, py: Python<'_>) -> PyResult<String> {
        json(py.detach(|| work::recordings().list()).map_err(fault)?)
    }

    fn recorder_forget(&self, id: &str) -> PyResult<()> {
        if cfg!(feature = "selftest") {
            // `scripts/check_beeps.py` reads where the pauses were.
            return Ok(());
        }
        work::recordings().forget(id).map_err(fault)
    }

    fn secret_get(&self, py: Python<'_>, name: &str) -> PyResult<Option<String>> {
        py.detach(|| self.keys.get(name)).map_err(fault)
    }

    fn secret_set(&self, py: Python<'_>, name: &str, value: &str) -> PyResult<()> {
        py.detach(|| self.keys.set(name, value)).map_err(fault)
    }

    fn secret_delete(&self, py: Python<'_>, name: &str) -> PyResult<()> {
        py.detach(|| self.keys.delete(name)).map_err(fault)
    }

    fn may_work(&self) -> bool {
        work::may_write()
    }

    fn work_begins(&self) {
        work::begins(&self.app, Kind::Write);
    }

    fn work_ended(&self) {
        work::finished(&self.app);
    }

    fn model_is_loaded(&self, loaded: bool) {
        work::model_is_loaded(loaded);
    }

    fn model_is_here(&self) -> bool {
        cfg!(feature = "selftest") || speech::model::is_here(&self.models)
    }

    fn model_path(&self) -> PathBuf {
        self.models.join(speech::model::NAME)
    }

    fn model_bytes(&self) -> u64 {
        speech::model::BYTES
    }

    fn download_state(&self) -> PyResult<String> {
        json(self.download.state())
    }

    fn download_start(&self) {
        self.download.start(&self.app, &self.models);
    }

    fn speech_calls<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyDict>> {
        let calls = PyDict::new(py);
        for (name, address) in speech::calls() {
            calls.set_item(name, address)?;
        }
        Ok(calls)
    }

    fn model_state(&self, py: Python<'_>) -> PyResult<String> {
        json(py.detach(|| work::model_state(&self.app)).map_err(fault)?)
    }

    fn ask_model(&self, py: Python<'_>, instructions: &str, text: &str) -> PyResult<String> {
        json(py.detach(|| work::ask_model(&self.app, instructions, text)).map_err(fault)?)
    }

    fn share(&self, py: Python<'_>, file: PathBuf, name: &str) -> PyResult<()> {
        py.detach(|| work::share(&self.app, &file, name)).map_err(fault)
    }

    fn log(&self, line: &str) {
        work::recordings().log().line(line);
    }

    fn http<'py>(
        &self,
        py: Python<'py>,
        method: &str,
        url: &str,
        headers: Vec<(String, String)>,
        body: Vec<u8>,
        seconds: f64,
    ) -> PyResult<Reply<'py>> {
        let wait = Duration::try_from_secs_f64(seconds).unwrap_or(Duration::from_secs(60));
        let answer = py.detach(|| web::ask(method, url, &headers, body, wait)).map_err(|fault| match fault {
            Fault::Late => PyTimeoutError::new_err("late"),
            Fault::NotReached => PyConnectionError::new_err("not reached"),
        })?;
        Ok((answer.status, answer.headers, PyBytes::new(py, &answer.body)))
    }
}
