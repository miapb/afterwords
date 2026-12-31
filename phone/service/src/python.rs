//! Starts Python inside the app and hands it the requests of the interface.

use std::ffi::{CStr, CString, c_int};
use std::fmt;
use std::path::{Path, PathBuf};

use pyo3::ffi;
use pyo3::prelude::*;
use pyo3::types::{PyBytes, PyList};

const VERSION: &str = "python3.14";

unsafe extern "C" {
    /// The part of pydantic that is written in Rust, built into this app.
    fn PyInit__pydantic_core() -> *mut ffi::PyObject;
}
// Without this the linker would leave it out, as nothing else asks for it.
extern crate _pydantic_core as _;

/// Where Python's own files lie, and the service with its packages.
pub struct Places {
    pub home: PathBuf,
    pub app: PathBuf,
}

#[derive(Debug)]
pub struct Fault(String);

impl fmt::Display for Fault {
    fn fmt(&self, f: &mut fmt::Formatter) -> fmt::Result {
        f.write_str(&self.0)
    }
}

impl From<PyErr> for Fault {
    fn from(error: PyErr) -> Self {
        // Where it went wrong. Before the service runs, nothing has read a meeting.
        Self(Python::attach(|py| {
            let trace = error.traceback(py).and_then(|trace| trace.format().ok()).unwrap_or_default();
            format!("{error}\n{trace}")
        }))
    }
}

pub struct Answer {
    pub status: u16,
    pub headers: Vec<(String, String)>,
    pub body: Vec<u8>,
}

/// Once for each start of the app. The thread that calls this gives Python away again.
pub fn start(
    places: &Places,
    data: &Path,
    phone: impl FnOnce(Python<'_>) -> PyResult<Py<PyAny>>,
) -> Result<(), Fault> {
    let lib = places.home.join("lib").join(VERSION);
    let paths = [places.app.clone(), lib.clone(), lib.join("lib-dynload")];
    // SAFETY: Python doesn't run yet, and the name lives as long as the app.
    let added = unsafe { ffi::PyImport_AppendInittab(c"pydantic_core._pydantic_core".as_ptr(), Some(core_module)) };
    if added != 0 {
        return Err(Fault("no memory for Python".into()));
    }
    let mut config = Config::new()?;
    config.text(c"home", &places.home)?;
    config.texts(c"module_search_paths", &paths)?;
    config.number(c"utf8_mode", 1)?;
    // The app's own folder can't be written to on an iPhone, and what can be made ahead is there.
    config.number(c"write_bytecode", 0)?;
    // Python would look for its files in the folders of a computer.
    config.number(c"site_import", 0)?;
    config.number(c"install_signal_handlers", 0)?;
    config.start()?;
    // SAFETY: this thread has just started Python and holds it. Every other use attaches by itself.
    unsafe { ffi::PyEval_SaveThread() };
    Python::attach(|py| {
        let data = data.to_str().ok_or_else(|| Fault("the app's folder has no plain name".into()))?;
        py.import("phone_app")?.call_method1("start", (phone(py)?, data))?;
        Ok(())
    })
}

unsafe extern "C" fn core_module() -> *mut ffi::PyObject {
    // SAFETY: Python calls this once, when the package is imported.
    unsafe { PyInit__pydantic_core() }
}

/// Waits for the answer. Never from a thread that something else waits for.
pub fn request(method: &str, path: &str, headers: Vec<(String, String)>, body: &[u8]) -> Result<Answer, Fault> {
    Python::attach(|py| {
        let given = (method, path, PyList::new(py, headers)?, PyBytes::new(py, body));
        let answer = py.import("phone_app")?.call_method1("request", given)?;
        let (status, headers, body) = answer.extract()?;
        Ok(Answer { status, headers, body })
    })
}

/// A recording began or ended, the speech model came, or the app was opened or left.
pub fn changed() -> Result<(), Fault> {
    Python::attach(|py| {
        py.import("phone_app")?.call_method0("changed")?;
        Ok(())
    })
}

struct Config(*mut ffi::PyInitConfig);

impl Config {
    fn new() -> Result<Self, Fault> {
        // SAFETY: may be called before Python runs. What comes back is freed in `drop`.
        let config = unsafe { ffi::PyInitConfig_Create() };
        if config.is_null() { Err(Fault("no memory for Python".into())) } else { Ok(Self(config)) }
    }

    fn check(&self, answer: c_int) -> Result<(), Fault> {
        if answer >= 0 {
            return Ok(());
        }
        let mut why = std::ptr::null();
        // SAFETY: the text belongs to the config and is copied here.
        let why = unsafe {
            ffi::PyInitConfig_GetError(self.0, &mut why);
            if why.is_null() { "unknown".into() } else { CStr::from_ptr(why).to_string_lossy().into_owned() }
        };
        Err(Fault(format!("Python did not start: {why}")))
    }

    fn number(&mut self, name: &CStr, value: u64) -> Result<(), Fault> {
        // SAFETY: the config is alive.
        self.check(unsafe { ffi::PyInitConfig_SetInt(self.0, name.as_ptr(), value) })
    }

    fn text(&mut self, name: &CStr, value: &Path) -> Result<(), Fault> {
        let value = c_path(value)?;
        // SAFETY: Python copies the text.
        self.check(unsafe { ffi::PyInitConfig_SetStr(self.0, name.as_ptr(), value.as_ptr()) })
    }

    fn texts(&mut self, name: &CStr, values: &[PathBuf]) -> Result<(), Fault> {
        let values = values.iter().map(|value| c_path(value)).collect::<Result<Vec<_>, _>>()?;
        let mut pointers: Vec<_> = values.iter().map(|value| value.as_ptr()).collect();
        // SAFETY: Python copies the texts.
        self.check(unsafe {
            ffi::PyInitConfig_SetStrList(self.0, name.as_ptr(), pointers.len(), pointers.as_mut_ptr().cast())
        })
    }

    fn start(self) -> Result<(), Fault> {
        // SAFETY: called once in the life of the app.
        self.check(unsafe { ffi::Py_InitializeFromInitConfig(self.0) })
    }
}

impl Drop for Config {
    fn drop(&mut self) {
        // SAFETY: made in `new` and not freed before.
        unsafe { ffi::PyInitConfig_Free(self.0) };
    }
}

fn c_path(path: &Path) -> Result<CString, Fault> {
    path.to_str().and_then(|path| CString::new(path).ok()).ok_or_else(|| Fault("a folder has no plain name".into()))
}

#[cfg(test)]
mod tests {
    use pyo3::types::PyModule;

    use super::*;

    /// Python, pydantic and the service as they are built into the app, with an invented phone.
    #[test]
    fn the_service_answers_inside_the_app() {
        let dir = tempfile::tempdir().unwrap();
        let phone = |py: Python<'_>| {
            let file = include_str!("../../engine/app/try_phone_app.py");
            let invented = PyModule::from_code(py, &CString::new(file)?, c"try_phone_app.py", c"try_phone_app")?;
            Ok(invented.getattr("Native")?.call1((py.import("pathlib")?.call_method1("Path", (dir.path(),))?,))?.unbind())
        };
        start(&crate::on_this_computer(), &dir.path().join("data"), phone).unwrap();
        let ask = |method, path, body: &str| {
            request(method, path, vec![("content-type".into(), "application/json".into())], body.as_bytes()).unwrap()
        };
        let answer = ask("GET", "/settings", "");
        assert_eq!(answer.status, 200, "{}", String::from_utf8_lossy(&answer.body));
        let refused = ask("PATCH", "/settings", r#"{"audio_retention_hours": "words"}"#);
        assert_eq!(refused.status, 422);
        assert_eq!(ask("GET", "/meetings?limit=5", "").body, b"[]");
        changed().unwrap();
    }
}
