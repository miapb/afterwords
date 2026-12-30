//! The way to the phone's own code. On a computer there is none, so that the rest can be checked there.

use serde::de::DeserializeOwned;
use serde::Serialize;
use tauri::Wry;
use tauri::plugin::PluginApi;

#[cfg(target_os = "ios")]
tauri::ios_plugin_binding!(init_plugin_recorder);

pub struct Native {
    #[cfg(mobile)]
    handle: tauri::plugin::PluginHandle<Wry>,
}

impl Native {
    #[cfg(target_os = "ios")]
    pub fn new<C: DeserializeOwned>(api: &PluginApi<Wry, C>) -> Result<Self, Box<dyn std::error::Error>> {
        Ok(Self { handle: api.register_ios_plugin(init_plugin_recorder)? })
    }

    #[cfg(target_os = "android")]
    pub fn new<C: DeserializeOwned>(api: &PluginApi<Wry, C>) -> Result<Self, Box<dyn std::error::Error>> {
        Ok(Self { handle: api.register_android_plugin("app.afterwords.recorder", "RecorderPlugin")? })
    }

    #[cfg(not(mobile))]
    pub fn new<C: DeserializeOwned>(_api: &PluginApi<Wry, C>) -> Result<Self, Box<dyn std::error::Error>> {
        Ok(Self {})
    }

    /// Calls the phone's code and waits for the answer. The error is a fixed word, as in `recorder_core::Error`.
    #[cfg(mobile)]
    pub fn call<T: DeserializeOwned>(&self, command: &str, payload: impl Serialize) -> Result<T, String> {
        use tauri::plugin::mobile::PluginInvokeError;
        self.handle.run_mobile_plugin(command, payload).map_err(|error| {
            crate::engine().log().line(&format!("{command} failed: {error}"));
            match error {
                PluginInvokeError::InvokeRejected(response) => response.code.unwrap_or_else(|| "phone".to_owned()),
                _ => "phone".to_owned(),
            }
        })
    }

    #[cfg(not(mobile))]
    pub fn call<T: DeserializeOwned>(&self, _command: &str, _payload: impl Serialize) -> Result<T, String> {
        Err("phone".to_owned())
    }
}
