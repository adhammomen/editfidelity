//! Drive goose's developer `edit` tool. Built by `editfidelity install goose` as an example of
//! goose's own `goose` crate (so it links the pinned source exactly as released) and run as a
//! binary.
//!
//! Reads {"requests": [...]} on stdin, one request per cell:
//! {"workdir": str, "edit": {"path": str, "before": str, "after": str}}
//! and writes one JSON line on stdout: a list of results.
//!
//! `EditTools::file_edit_with_cwd` is the function goose's developer extension calls for the
//! `edit` tool; its `CallToolResult` (`is_error` plus text) is what the model is shown. A panic
//! would leave that channel, so each call runs under `catch_unwind`.

use std::io::Read;
use std::panic::{catch_unwind, AssertUnwindSafe};
use std::path::Path;

use goose::agents::platform_extensions::developer::edit::{EditTools, FileEditParams};
use rmcp::model::ContentBlock;
use serde_json::{json, Value};

fn run(request: &Value) -> Value {
    let workdir = request["workdir"].as_str().expect("workdir");
    let edit = &request["edit"];
    let params = FileEditParams {
        path: edit["path"].as_str().expect("path").to_string(),
        before: edit["before"].as_str().expect("before").to_string(),
        after: edit["after"].as_str().expect("after").to_string(),
    };
    let outcome = catch_unwind(AssertUnwindSafe(|| {
        EditTools::new().file_edit_with_cwd(params, Some(Path::new(workdir)))
    }));
    match outcome {
        Ok(result) => {
            let text: Vec<String> = result
                .content
                .iter()
                .filter_map(|c| match c {
                    ContentBlock::Text(t) => Some(t.text.clone()),
                    _ => None,
                })
                .collect();
            let failed = result.is_error.unwrap_or(false);
            json!({
                "reported": if failed { "error" } else { "ok" },
                "message": text.join("\n"),
                "exception_type": null,
            })
        }
        Err(panic) => {
            let message = panic
                .downcast_ref::<String>()
                .cloned()
                .or_else(|| panic.downcast_ref::<&str>().map(|s| s.to_string()))
                .unwrap_or_default();
            json!({"reported": "exception", "message": message, "exception_type": "panic"})
        }
    }
}

fn main() {
    let mut input = String::new();
    std::io::stdin().read_to_string(&mut input).expect("stdin");
    let payload: Value = serde_json::from_str(&input).expect("json");
    let results: Vec<Value> = payload["requests"]
        .as_array()
        .expect("requests")
        .iter()
        .map(run)
        .collect();
    println!("{}", Value::Array(results));
}
