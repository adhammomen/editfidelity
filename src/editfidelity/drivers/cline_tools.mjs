// Drive cline's SDK file-edit tools (`editor`, `apply_patch`) from @cline/core. Runs under Node
// with EDITFIDELITY_ENV pointing at the installed environment (work/tools/cline).
//
// Reads {"requests": [...]} on stdin, one request per cell:
//   {"tool": "editor" | "apply_patch", "workdir": str, "edit": {...}}
// and writes one JSON line on stdout: a list of results.
//
// Each tool is built with @cline/core's own createDefaultTools and the default executors, with
// cwd set to the work directory, and called through the tool's `execute`: the function cline's
// agent loop calls, whose return value ({success, result | error}) is what the model is shown.
// A value thrown out of `execute` has left that channel; the agent loop catches it one level up.

import * as path from "node:path";
import { pathToFileURL } from "node:url";

const env = process.env.EDITFIDELITY_ENV;
const core = await import(
	pathToFileURL(path.join(env, "node_modules", "@cline", "core", "dist", "index.js")).href
);

// cline offers a model one of the two: `editor` by default, `apply_patch` instead of it where
// its model routing says so (OpenAI-native providers), so each is built on its own.
function build(workdir, name) {
	const tools = core.createDefaultTools({
		executors: {
			editor: core.createEditorExecutor(),
			applyPatch: core.createApplyPatchExecutor(),
		},
		cwd: workdir,
		enableReadFiles: false,
		enableSearch: false,
		enableBash: false,
		enableWebFetch: false,
		enableSkills: false,
		enableAskQuestion: false,
		enableEditor: name === "editor",
		enableApplyPatch: name === "apply_patch",
	});
	return tools.find((t) => t.name === name);
}

const CONTEXT = { agentId: "editfidelity", conversationId: "editfidelity", iteration: 1 };

async function run(request) {
	const tool = build(request.workdir, request.tool);
	if (!tool) throw new Error(`cline tool ${request.tool} is not available`);
	try {
		const out = await tool.execute(request.edit, CONTEXT);
		if (out && out.success === false) {
			return { reported: "error", message: String(out.error ?? out.result ?? ""), exception_type: null };
		}
		return { reported: "ok", message: String(out?.result ?? out ?? ""), exception_type: null };
	} catch (err) {
		return {
			reported: "exception",
			message: String(err?.message ?? err),
			exception_type: err?.name ?? typeof err,
		};
	}
}

let input = "";
for await (const chunk of process.stdin) input += chunk;
const results = [];
for (const request of JSON.parse(input).requests) results.push(await run(request));
// @cline/core leaves a timer on the event loop that would hold the process open for ~30 s.
process.stdout.write(`${JSON.stringify(results)}\n`, () => process.exit(0));
