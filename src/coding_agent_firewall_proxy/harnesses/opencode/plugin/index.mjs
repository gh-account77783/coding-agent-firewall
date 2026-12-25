// Official @opencode/plugin 2.2.5 server contract. No provider interception.
// The SDK's Plugin.define is an identity helper; a structural export needs no
// copied SDK or separately installed runtime dependency.
import { spawn } from "node:child_process";
import { appendFileSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { choiceForms } from "./choice-form.mjs";
import { requireSurface } from "./compatibility.mjs";

const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
const equal = (a, b) => JSON.stringify(a) === JSON.stringify(b);
// OpenCode 2.2.5 subagents cannot nest; a deeper chain is still followed up to this bound.
const MAX_SUBAGENT_DEPTH = 8;

const EVERY_TIME = "Approve every time in this session";
const SHOW = "Show the whole action", NEXT = "Next part", BACK = "Back to the question";
const EFFECTS = ["allow", "ask", "deny"];
const LARGEST_ANSWER = 1024 * 1024;

// One firewall process for this OpenCode server, started by the first event. When it ends or stops answering,
// everything still waiting for it is withheld, and the next event starts a new one.
export function helper(config, deadline = 195000) {  // review 180 s + margin
  let child, last = 0;
  const waiting = new Map();
  const stop = (owner, message) => {
    if (child !== owner) return;
    child = undefined;
    const lost = [...waiting.values()];
    waiting.clear();
    for (const request of lost) request.reject(new Error(message));
    owner.kill();
  };
  const start = () => {
    const owner = spawn(config.bridge[0], [...config.bridge.slice(1), "--config", config.path, "--serve"],
      { stdio: ["pipe", "pipe", "pipe"], windowsHide: true });
    let rest = "";
    owner.stdout.setEncoding("utf8");
    owner.stdout.on("data", chunk => {
      if (child !== owner) return;
      const lines = (rest + chunk).split("\n");
      rest = lines.pop();
      if (rest.length > LARGEST_ANSWER) return stop(owner, "Firewall bridge response too large; action withheld");
      for (const line of lines) {
        let answer;
        try { answer = JSON.parse(line); } catch { /* handled below */ }
        const request = waiting.get(answer?.request);
        if (!request || !EFFECTS.includes(answer.result?.effect))
          return stop(owner, "Firewall bridge unavailable or malformed; action withheld");
        waiting.delete(answer.request);
        request.resolve(answer.result);
      }
    });
    owner.stderr.resume(); // Private detailed activity is in backend.log.
    owner.stdin.on("error", () => {});
    owner.on("error", () => stop(owner, "Firewall bridge could not start; action withheld"));
    owner.on("close", () => stop(owner, "Firewall bridge ended; action withheld"));
    owner.unref(); // It ends when its input closes, so it never keeps OpenCode open.
    return owner;
  };
  const send = data => new Promise((resolve, reject) => {
    const owner = child ??= start();
    const request = ++last;
    const timer = setTimeout(() => stop(owner, "Firewall bridge deadline exceeded; action withheld"), deadline);
    waiting.set(request, { resolve: value => { clearTimeout(timer); resolve(value); },
      reject: error => { clearTimeout(timer); reject(error); } });
    owner.stdin.write(JSON.stringify({ request, event: data }) + "\n");
  });
  send.close = () => child?.stdin.end();
  return send;
}

// OpenCode goes on without a plugin whose setup fails. Where the firewall cannot work, the plugin
// therefore stays and refuses every tool.
async function refuseAll(ctx, reason) {
  const hook = await ctx.tool.hook("execute.before", async () => { throw new Error(reason); });
  return async () => { await hook.dispose(); };
}

export async function setup(ctx, config, send = helper(config)) {
  if (ctx.location?.directory !== config.workspace && typeof ctx.tool?.hook === "function")
    return refuseAll(ctx, `The firewall protects ${config.workspace}, but OpenCode works in ${ctx.location?.directory}. ` +
      "Nothing runs here. Tell the user to close OpenCode and start it again in the folder of the project.");
  requireSurface(ctx, config, ["session.hook", "session.get", "permission.hook", "tool.hook"], "server");
  if (config.native_choice_forms)
    requireSurface(ctx, config, ["rpc.register", "event.subscribe", "permission.assert"], "approval forms");
  else requireSurface(ctx, config, ["tool.list"], "question tools");
  let lane = Promise.resolve();
  const submissions = new Map();
  const waiting = new Map();
  const registrations = [];
  const forms = config.native_choice_forms ? await choiceForms(ctx) : undefined;
  if (forms) registrations.push(forms);
  const activity = (phase, identity = "") => {
    if (config.directory) appendFileSync(join(config.directory, "backend.log"),
      `${new Date().toISOString()} INFO native_plugin phase=${phase} id=${identity}\n`);
  };
  // A subagent runs in a child session. Everything it does is reported under the root
  // (main) conversation, whose human instructions stay the only authority.
  const lineage = new Map();   // sessionID -> null for a root, or { root, type } for a subagent
  const rootContext = new Map();   // root sessionID -> { agent, messageID } of its latest tool call
  const resolve = async sessionID => {
    if (lineage.has(sessionID)) return lineage.get(sessionID);
    let current = sessionID, type;
    for (let depth = 0; ; depth++) {
      const session = await ctx.session.get({ sessionID: current });
      const info = session.data ?? session;
      if (current === sessionID) type = info.agent;
      if (!info.parentID) break;
      if (depth >= MAX_SUBAGENT_DEPTH) throw new Error("Subagent nesting is deeper than the firewall follows; refused");
      current = info.parentID;
    }
    const child = current === sessionID ? null : { root: current, type: typeof type === "string" ? type : undefined };
    lineage.set(sessionID, child);
    return child;
  };
  // Tools called by a Code Mode script arrive with the call ID of the script (`execute`), which is still running.
  // Each gets an ID of its own, so that it is a separate action and not a repetition of the script.
  const running = new Map();   // session and native ID -> { calls: [{ tool, input, id }], inner: how many so far }
  const callKey = event => `${event.sessionID}\n${event.id}`;
  const callID = event => {
    const owner = running.get(callKey(event));
    return owner && event.tool !== "execute" ? `${event.id}.${++owner.inner}` : event.id;
  };
  const started = action => {
    const key = callKey(action.native);
    if (action.tool === "execute") running.set(key, { inner: 0, calls: [] });
    else running.get(key)?.calls.push({ tool: action.tool, input: action.input, id: action.id });
  };
  const finished = event => {
    const key = callKey(event), owner = running.get(key);
    if (event.tool === "execute") running.delete(key);
    const index = owner && event.tool !== "execute"
      ? owner.calls.findIndex(call => call.tool === event.tool && equal(call.input, event.input)) : -1;
    return index < 0 ? event.id : owner.calls.splice(index, 1)[0].id;
  };
  const emit = (operation, sessionID, extra = {}) => send({ operation, sessionID,
    workspace: config.workspace, ...extra });
  registrations.push(await ctx.session.hook("prompt", async event => {
    const child = await resolve(event.sessionID);
    if (child) {
      // The task a parent agent gave its subagent: never a user instruction.
      const result = await emit("subagent", child.root, { agent: { id: event.sessionID, type: child.type },
        messageID: event.messageID });
      if (result.effect !== "allow") throw new Error(result.reason);
      return;
    }
    const result = await emit("prompt", event.sessionID, { text: event.prompt.text, messageID: event.messageID });
    if (result.effect !== "allow") throw new Error(result.reason);
    submissions.set(event.sessionID, event.messageID);
  }));
  // Only our plugin-owned question invocation is allowed here. Explicit
  // native deny rules are final and run before this evaluation hook.
  registrations.push(await ctx.permission.hook("evaluate", event => {
    if (event.action !== "question") return;
    const pending = waiting.get(event.source?.id);
    if (pending && pending.sessionID === event.sessionID && pending.messageID === event.source?.messageID) {
      event.effect = "allow";
    }
  }));
  registrations.push(await ctx.tool.hook("execute.before", async event => {
    let unlock;
    const previous = lane;
    const slot = new Promise(resolve => { unlock = resolve; });
    // A timed-out waiter must not let later tools overtake the still-live owner.
    lane = previous.then(() => slot);
    // A child session whose start was not recorded stays unknown here, has no submission and is withheld.
    const child = lineage.get(event.sessionID);
    const root = child ? child.root : event.sessionID;
    if (!child && lineage.has(root)) rootContext.set(root, { agent: event.agent, messageID: event.messageID });
    const agent = child ? { id: event.sessionID, type: child.type } : undefined;
    const submission = submissions.get(root);
    let result, pending, batch, queueTimer;
    const action = { operation: "review", sessionID: root, workspace: config.workspace,
      tool: event.tool, id: callID(event), messageID: event.messageID, input: structuredClone(event.input),
      ...(agent ? { agent } : {}) };
    // The human answers in the root session; a subagent cannot show questions of its own.
    const asker = child ? { sessionID: root, agent: rootContext.get(root)?.agent ?? event.agent,
      messageID: rootContext.get(root)?.messageID ?? submission, id: event.id } : event;
    try {
      // With an unlimited approval wait, queued tools wait for the owner too.
      await (config.approval_timeout == null ? previous : Promise.race([previous, new Promise((_, reject) => {
        queueTimer = setTimeout(() => reject(new Error("Firewall review queue expired")), 275000);
      })]));
      clearTimeout(queueTimer);
      if (!submission) throw new Error("The firewall has no message from the user for this work, so the action did not run.");
      // The work of a subagent goes on after a new message; its check then reads that message too.
      if (!child && submission !== submissions.get(root))
        throw new Error("The user sent a new message before this action was checked, so it did not run. Read that message first.");
      result = await send(action);
      if (result.effect === "deny") throw new Error(result.reason);
      if (result.effect === "ask") {
        batch = result.batch;
        const resource = JSON.stringify({ tool: action.tool, input: action.input });
        if (Buffer.byteLength(resource) > 64000) throw new Error("Exact action exceeds native approval display limit");
        pending = { sessionID: asker.sessionID, messageID: asker.messageID };
        waiting.set(event.id, pending);
        const question = forms ? undefined : (await ctx.tool.list()).find(tool => tool.name === "question");
        if (!forms && !question) throw new Error("Native OpenCode question tool is unavailable; action withheld");
        const controller = new AbortController();
        let settled = false, failure, answer, assertion;
        const parts = Array.isArray(result.parts) ? result.parts : [];
        let page = 0;   // 0 is the question; reading its parts answers nothing
        const prompt = {
          header: "Firewall approval",
          // Same text as the Codex form, short enough that the answers below it stay visible in a small window.
          // The exact JSON is shown if the bridge sent no text.
          question: result.question ?? `Run this action?\n${resource}`,
          options: [{ label: "Deny", description: "" },
                    { label: "Approve once", description: "" },
                    ...(result.session_choice ? [{ label: EVERY_TIME, description: "Until you close OpenCode" }] : []),
                    ...(parts.length ? [{ label: SHOW, description: "" }] : [])],
          multiple: false,
        };
        // Enter turns the page of a part, so that somebody who reads on cannot decide by accident.
        const shown = () => page === 0 ? prompt : { ...prompt, question: parts[page - 1],
          options: [{ label: page < parts.length ? NEXT : BACK, description: "" }, ...prompt.options.slice(0, 2)] };
        const open = () => {
          settled = false;
          assertion = (forms ? forms.ask(shown(), asker, controller.signal) :
            question.execute({ questions: [shown()] }, { sessionID: asker.sessionID,
              agent: asker.agent, messageID: asker.messageID, id: event.id,
              signal: controller.signal, progress: async () => {} }))
            .then(value => { answer = value; settled = true; }, error => { failure = error; settled = true; });
        };
        const turned = () => {
          const label = answer?.output?.answers;
          if (failure || !parts.length || !equal(label, [[page === 0 ? SHOW : page < parts.length ? NEXT : BACK]])) return false;
          page = (page + 1) % (parts.length + 1);
          return true;
        };
        open();
        activity("native_form_open", event.id);
        try {
          for (;;) {
            if (settled) {
              if (!turned()) break;
              open();
            }
            if (result.deadline != null && Date.now() / 1000 >= result.deadline)
              throw Object.assign(new Error("Native firewall approval expired"), { code: "expired" });
            const check = await emit("check", root, { batch, action });
            if (check.effect !== "ask") throw new Error(check.reason);
            await sleep(150);
          }
          if (failure) throw failure;
          const values = answer?.output?.answers;
          const always = page === 0 && result.session_choice === true && equal(values, [[EVERY_TIME]]);
          const approved = always || equal(values, [["Approve once"]]);
          if (!approved && !equal(values, [["Deny"]]))
            throw Object.assign(new Error("Native approval returned an invalid answer"), { code: "invalid" });
          activity(approved ? "native_form_approved" : "native_form_declined", event.id);
          result = await emit("answer", root, { batch, action, reply: always ? "session" : approved ? "once" : "reject" });
          if (result.effect !== "allow") throw new Error(result.reason);
        } finally {
          controller.abort();
          await Promise.race([assertion, sleep(1000)]);
        }
      }
      if (!equal(action.input, event.input) || action.tool !== event.tool) throw new Error("Tool input changed during firewall review");
      started({ tool: action.tool, input: action.input, id: action.id, native: event });
    } catch (error) {
      if (batch) {
        const canceled = await emit("cancel", root, { batch, cause: error.code ?? "unavailable" }).catch(() => undefined);
        if (["dismissed", "expired", "invalid"].includes(error.code) && canceled?.reason) throw new Error(canceled.reason);
      }
      throw error;
    } finally {
      clearTimeout(queueTimer);
      if (batch) waiting.delete(event.id);
      unlock();
    }
  }));
  registrations.push(await ctx.tool.hook("execute.after", async event => {
    const child = lineage.get(event.sessionID);
    const result = await emit("result", child ? child.root : event.sessionID, { tool: event.tool, id: finished(event),
      input: event.input, status: event.status,
      result: event.status === "completed" ? event.result : { error: String(event.error) },
      ...(child ? { agent: { id: event.sessionID, type: child.type } } : {}) });
    if (result.effect !== "allow") throw new Error(result.reason);
  }));
  if (config.ready_path) writeFileSync(config.ready_path, JSON.stringify({
    nonce: config.nonce, version: ctx.app.version, workspace: ctx.location.directory,
  }));
  return async () => {
    for (const r of registrations.reverse()) await r.dispose();
    send.close?.();
  };
}

export default {
  id: "coding-agent-firewall",
  async setup(ctx) {
    try {
      return await setup(ctx, JSON.parse(readFileSync(process.env.CODING_AGENT_FIREWALL_OPENCODE_CONFIG, "utf8")));
    } catch (error) {
      if (typeof ctx.tool?.hook !== "function") throw error;
      return refuseAll(ctx, `The firewall could not start in this session (${error?.message ?? error}), so nothing ` +
        "runs. Tell the user to close OpenCode and start it again with the firewall.");
    }
  },
};
