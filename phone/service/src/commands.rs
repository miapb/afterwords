use tauri::command;
use tauri::ipc::{InvokeBody, Request, Response};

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
    let body = match request.body() {
        InvokeBody::Raw(body) => body.clone(),
        InvokeBody::Json(_) => return Err("no body".into()),
    };
    let answer = tauri::async_runtime::spawn_blocking(move || {
        if !crate::started() {
            return Err("not-started".to_owned());
        }
        // The reason is in the log of the service itself, and may not be shown: it can hold a meeting's text.
        crate::python::request(&method, &path, headers, &body).map_err(|_| "service".to_owned())
    });
    let answer = answer.await.map_err(|_| "service")??;
    let head = serde_json::to_vec(&(answer.status, answer.headers)).map_err(|_| "service")?;
    let mut all = u32::try_from(head.len()).map_err(|_| "service")?.to_be_bytes().to_vec();
    all.extend(head);
    all.extend(answer.body);
    Ok(Response::new(all))
}
