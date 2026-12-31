//! The keys that the person typed, in the phone's own place for them: the keychain of an iPhone, and on Android a file
//! that only a key inside the phone's safe chip opens.

use std::path::PathBuf;

#[cfg_attr(target_vendor = "apple", allow(dead_code))]
pub struct Keys {
    /// Only this app can read it, and it is in no backup.
    pub folder: PathBuf,
}

#[cfg(target_vendor = "apple")]
mod apple {
    use security_framework::passwords;

    const SERVICE: &str = "app.afterwords.phone";
    /// Apple's number for a key that isn't there.
    const NOT_FOUND: i32 = -25300;

    impl super::Keys {
        pub fn get(&self, name: &str) -> Result<Option<String>, String> {
            match passwords::get_generic_password(SERVICE, name) {
                Ok(value) => String::from_utf8(value).map(Some).map_err(|_| "the key can't be read".into()),
                Err(error) if error.code() == NOT_FOUND => Ok(None),
                Err(error) => Err(format!("keychain {}", error.code())),
            }
        }

        pub fn set(&self, name: &str, value: &str) -> Result<(), String> {
            passwords::set_generic_password(SERVICE, name, value.as_bytes())
                .map_err(|error| format!("keychain {}", error.code()))
        }

        pub fn delete(&self, name: &str) -> Result<(), String> {
            match passwords::delete_generic_password(SERVICE, name) {
                Err(error) if error.code() != NOT_FOUND => Err(format!("keychain {}", error.code())),
                _ => Ok(()),
            }
        }
    }
}

#[cfg(not(target_vendor = "apple"))]
mod files {
    use std::fs;
    use std::io::ErrorKind;
    use std::path::PathBuf;

    #[cfg(target_os = "android")]
    use tauri_plugin_recorder::work::{seal, unseal};

    /// On a computer the app is only for tests.
    #[cfg(not(target_os = "android"))]
    fn seal(text: &[u8]) -> Result<Vec<u8>, String> {
        Ok(text.iter().map(|byte| byte ^ 0x5a).collect())
    }
    #[cfg(not(target_os = "android"))]
    use seal as unseal;

    impl super::Keys {
        fn file(&self, name: &str) -> PathBuf {
            // A name can hold the address of a service.
            let name: String = name.bytes().map(|byte| format!("{byte:02x}")).collect();
            self.folder.join(name)
        }

        pub fn get(&self, name: &str) -> Result<Option<String>, String> {
            let sealed = match fs::read(self.file(name)) {
                Ok(sealed) => sealed,
                Err(error) if error.kind() == ErrorKind::NotFound => return Ok(None),
                Err(error) => return Err(error.kind().to_string()),
            };
            String::from_utf8(unseal(&sealed)?).map(Some).map_err(|_| "the key can't be read".into())
        }

        pub fn set(&self, name: &str, value: &str) -> Result<(), String> {
            let sealed = seal(value.as_bytes())?;
            let half = self.file(name).with_extension("new");
            fs::create_dir_all(&self.folder)
                .and_then(|()| fs::write(&half, sealed))
                .and_then(|()| fs::rename(&half, self.file(name)))
                .map_err(|error| error.kind().to_string())
        }

        pub fn delete(&self, name: &str) -> Result<(), String> {
            match fs::remove_file(self.file(name)) {
                Err(error) if error.kind() != ErrorKind::NotFound => Err(error.kind().to_string()),
                _ => Ok(()),
            }
        }
    }

    #[cfg(test)]
    mod tests {
        #[test]
        fn a_key_is_kept_and_removed() {
            let dir = tempfile::tempdir().unwrap();
            let keys = crate::keys::Keys { folder: dir.path().join("keys") };
            let name = format!("openai:https://{}.example/v1", "a".repeat(60));
            assert_eq!(keys.get(&name), Ok(None));
            keys.set(&name, "invented").unwrap();
            assert_eq!(keys.get(&name).unwrap().as_deref(), Some("invented"));
            keys.delete(&name).unwrap();
            keys.delete(&name).unwrap();
            assert_eq!(keys.get(&name), Ok(None));
        }
    }
}
