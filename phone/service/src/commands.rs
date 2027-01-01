use serde_json::Value;
use tauri::command;
use tauri::ipc::{InvokeBody, Request, Response};

/// What the interface sent. An Android phone never gives bytes: there they come as a list of numbers.
fn bytes(body: &InvokeBody) -> Option<Vec<u8>> {
    match body {
        InvokeBody::Raw(body) => Some(body.clone()),
        InvokeBody::Json(Value::Array(numbers)) => {
            numbers.iter().map(|number| u8::try_from(number.as_u64()?).ok()).collect()
        }
        InvokeBody::Json(_) => None,
    }
}

/// For `scripts/emulator-test.sh` and `scripts/simulator-test.sh`: that the interface itself reached the service.
#[cfg(feature = "selftest")]
fn tell(status: u16) {
    static ONCE: std::sync::Once = std::sync::Once::new();
    if status == 200 {
        ONCE.call_once(|| tauri_plugin_recorder::work::recordings().log().line("the interface got an answer"));
    }
}

/// One request of the interface. The method and the path stand in headers and the text or file in the body. The answer
/// is the length of its head in four bytes, the head as JSON, and the body.
#[command]
pub async fn request(request: Request<'_>) -> Result<Response, String> {
    let header = |name: &str| request.headers().get(name).and_then(|value| value.to_str().ok()).map(str::to_owned);
    let method = header("x-method").ok_or("no method")?;
    let path = header("x-path").ok_or("no path")?;
    let headers: Vec<_> = ["content-type", "accept", "if-match", "if-none-match"]
        .into_iter()
        .filter_map(|name| Some((name.to_owned(), header(&format!("x-{name}"))?)))
        .collect();
    let body = bytes(request.body()).ok_or("no body")?;
    let answer = tauri::async_runtime::spawn_blocking(move || {
        if !crate::started() {
            return Err("not-started".to_owned());
        }
        // The reason is in the log of the service itself, and may not be shown: it can hold a meeting's text.
        crate::python::request(&method, &path, headers, &body).map_err(|_| "service".to_owned())
    });
    let answer = answer.await.map_err(|_| "service")??;
    #[cfg(feature = "selftest")]
    tell(answer.status);
    let head = serde_json::to_vec(&(answer.status, answer.headers)).map_err(|_| "service")?;
    let mut all = u32::try_from(head.len()).map_err(|_| "service")?.to_be_bytes().to_vec();
    all.extend(head);
    all.extend(answer.body);
    Ok(Response::new(all))
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    #[test]
    fn a_body_comes_as_bytes_or_as_numbers() {
        assert_eq!(bytes(&InvokeBody::Raw(vec![0, 255])), Some(vec![0, 255]));
        assert_eq!(bytes(&InvokeBody::Json(json!([0, 255]))), Some(vec![0, 255]));
        assert_eq!(bytes(&InvokeBody::Json(json!([]))), Some(vec![]));
        for wrong in [json!([256]), json!([-1]), json!([1.5]), json!(["1"]), json!({}), json!(null)] {
            assert_eq!(bytes(&InvokeBody::Json(wrong.clone())), None, "{wrong}");
        }
    }
}
