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

export function bridge(config, data) {
  return new Promise((resolve, reject) => {
    const child = spawn(config.python, ["-m", "coding_agent_firewall_proxy.harnesses.opencode.bridge",
      "--config", config.path], { stdio: ["pipe", "pipe", "pipe"], windowsHide: true });
    let output = "", bytes = 0;
    const timer = setTimeout(() => { child.kill(); reject(new Error("Firewall bridge deadline exceeded")); }, 195000);  // review 180 s + margin
    child.stdout.on("data", chunk => {
      bytes += chunk.length;
      if (bytes > 1024 * 1024) { child.kill(); reject(new Error("Firewall bridge response too large")); }
      else output += chunk;
    });
    child.stderr.resume(); // Private detailed activity is in backend.log.
    child.on("error", error => { clearTimeout(timer); reject(error); });
    child.on("close", code => {
      clearTimeout(timer);
      try {
        const result = JSON.parse(output);
        if (!["allow", "ask", "deny"].includes(result.effect)) throw new Error("Invalid firewall response");
        if (code !== 0 && result.effect !== "deny") throw new Error("Firewall bridge exited unsuccessfully");
        resolve(result);
      } catch { reject(new Error("Firewall bridge unavailable or malformed; action withheld")); }
    });
    child.stdin.on("error", () => {});
    child.stdin.end(JSON.stringify(data));
  });
}

export async function setup(ctx, config, send = data => bridge(config, data)) {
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
      tool: event.tool, id: event.id, messageID: event.messageID, input: structuredClone(event.input),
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
      if (!submission || submission !== submissions.get(root))
        throw new Error("No fresh user submission or instruction changed while queued; action withheld");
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
        let settled = false, failure, answer;
        const prompt = {
          header: "Firewall approval",
          // Same first lines as the Codex and Claude Code forms, then the details.
          question: `${result.headline ? result.headline + "\n" : ""}Approve once = run once. Deny or Esc = deny. Chat Y/N does not answer this form.\n\nExact pending action (JSON):\n${resource}\n${result.review_summary ?? "Supervisor recommendation: " + (result.recommendation ?? "uncertain")}\nReason: ${result.reason}\nWorkspace: ${config.workspace}\nFirewall approval ${batch}. Approving releases only this action; native permissions still apply.`,
          options: [{ label: "Deny", description: "Withhold this exact action" },
                    { label: "Approve once", description: "Release this exact action once" }],
          multiple: false,
        };
        const assertion = (forms ? forms.ask(prompt, asker, controller.signal) :
          question.execute({ questions: [prompt] }, { sessionID: asker.sessionID,
            agent: asker.agent, messageID: asker.messageID, id: event.id,
            signal: controller.signal, progress: async () => {} }))
          .then(value => { answer = value; settled = true; }, error => { failure = error; settled = true; });
        activity("native_form_open", event.id);
        try {
          while (!settled) {
            if (result.deadline != null && Date.now() / 1000 >= result.deadline)
              throw Object.assign(new Error("Native firewall approval expired"), { code: "expired" });
            const check = await emit("check", root, { batch, action });
            if (check.effect !== "ask") throw new Error(check.reason);
            // Each check starts a short Python process; long waits poll gently.
            await sleep(result.deadline == null ? 1000 : 150);
          }
          if (failure) throw failure;
          const values = answer?.output?.answers;
          const approved = equal(values, [["Approve once"]]);
          if (!approved && !equal(values, [["Deny"]]))
            throw Object.assign(new Error("Native approval returned an invalid answer"), { code: "invalid" });
          activity(approved ? "native_form_approved" : "native_form_declined", event.id);
          result = await emit("answer", root, { batch, action, reply: approved ? "once" : "reject" });
          if (result.effect !== "allow") throw new Error(result.reason);
        } finally {
          controller.abort();
          await Promise.race([assertion, sleep(1000)]);
        }
      }
      if (!equal(action.input, event.input) || action.tool !== event.tool) throw new Error("Tool input changed during firewall review");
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
    const result = await emit("result", child ? child.root : event.sessionID, { tool: event.tool, id: event.id,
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
  };
}

export default {
  id: "coding-agent-firewall",
  async setup(ctx) {
    const config = JSON.parse(readFileSync(process.env.CODING_AGENT_FIREWALL_OPENCODE_CONFIG, "utf8"));
    return setup(ctx, config);
  },
};
