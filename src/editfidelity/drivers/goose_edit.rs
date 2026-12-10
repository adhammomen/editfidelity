//! Drive goose's developer `edit` tool. Built by `editfidelity install goose` as an example of
//! goose's own `goose` crate (so it links the pinned source exactly as released) and run as a
//! binary.
//!
//! Reads {"requests": [...]} on stdin, one request per cell:
//! {"workdir": str, "edit": {"path": str, "before": str, "after": str}}
//! and writes one JSON line on stdout: a list of results.
//!
//! The call goes through `DeveloperClient::call_tool` with the tool name `edit`, the entry point
//! goose's agent uses for the developer extension; it parses the arguments and hands them to
//! `EditTools::file_edit_with_cwd`. Its `CallToolResult` (`is_error` plus text) is what the model
//! is shown, and an `Err` from it is reported to the agent as a failed call. A panic would leave
//! both channels, so each call runs under `catch_unwind`.

use std::io::Read;
use std::panic::{catch_unwind, AssertUnwindSafe};
use std::path::PathBuf;

use goose::agents::platform_extensions::developer::DeveloperClient;
use goose::agents::platform_extensions::PlatformExtension;
use goose::agents::tool_execution::ToolCallContext;
use rmcp::model::ContentBlock;
use serde_json::{json, Value};
use tokio_util::sync::CancellationToken;

fn run(client: &DeveloperClient, runtime: &tokio::runtime::Runtime, request: &Value) -> Value {
    let workdir = request["workdir"].as_str().expect("workdir");
    let edit = &request["edit"];
    let arguments = json!({
        "path": edit["path"].as_str().expect("path"),
        "before": edit["before"].as_str().expect("before"),
        "after": edit["after"].as_str().expect("after"),
    });
    let ctx = ToolCallContext::new(
        "editfidelity".to_string(),
        Some(PathBuf::from(workdir)),
        None,
    );
    let outcome = catch_unwind(AssertUnwindSafe(|| {
        runtime.block_on(client.call_tool(
            &ctx,
            "edit",
            arguments.as_object().cloned(),
            CancellationToken::new(),
        ))
    }));
    match outcome {
        Ok(Ok(result)) => {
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
        Ok(Err(error)) => {
            json!({"reported": "error", "message": format!("{error:?}"), "exception_type": null})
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
    let runtime = tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()
        .expect("runtime");
    let client = DeveloperClient::new().expect("developer extension");
    let results: Vec<Value> = payload["requests"]
        .as_array()
        .expect("requests")
        .iter()
        .map(|request| run(&client, &runtime, request))
        .collect();
    println!("{}", Value::Array(results));
}
