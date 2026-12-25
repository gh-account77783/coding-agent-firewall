import { test } from "node:test";
import assert from "node:assert/strict";
import { existsSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import plugin, { setup } from "../../src/coding_agent_firewall_proxy/harnesses/opencode/plugin/index.mjs";

function fixture({ effect = "ask", reply = "once", auto = false, fail = false } = {}) {
  const hooks = {}, calls = [];
  const ctx = { app: { version: "2.2.5" }, location: { directory: "fixture" },
    session: { get: async () => ({ parentID: undefined }), hook: async (name, callback) => {
      hooks[name] = callback; return { dispose: async () => {} };
    } },
    tool: { hook: async (name, callback) => { hooks[name] = callback; return { dispose: async () => {} }; },
      list: async () => [{ name: "question", execute: async (input, context) => {
        const question = input.questions[0];
        assert.match(question.question, /"path":"fixture.txt"/);
        assert.equal(question.options[0].label, "Deny");
        const gate = { action: "question", sessionID: context.sessionID, effect: "ask",
          source: { id: context.id, messageID: context.messageID } };
        await hooks.evaluate(gate);
        assert.equal(gate.effect, "allow");
        // Native permission autoaccept is not an answer to a question form.
        if (auto) throw new Error("No human form answer");
        if (reply === "cancel") throw new Error("Form dismissed");
        return { output: { answers: [[reply === "once" ? "Approve once" : reply === "custom" ? "Y" : "Deny"]] } };
      } }],
    },
    permission: { hook: async (name, callback) => { hooks.evaluate = callback; return { dispose: async () => {} }; } },
  };
  const send = async data => {
    calls.push(data);
    if (fail && data.operation === "review") throw new Error("bridge unavailable");
    if (data.operation === "answer") return { effect: data.reply === "once" ? "allow" : "deny", reason: "Native decline" };
    return data.operation === "review" ? { effect, batch: "batch1", deadline: Date.now() / 1000 + 2,
      recommendation: "BLOCK", reason: "fixture" } : { effect: data.operation === "check" ? "ask" : "allow" };
  };
  return { ctx, hooks, calls, send };
}

for (const version of ["2.0.1", "2.9.0"]) {
  test(`compatible server interfaces accept observed version ${version}`, async () => {
    const f = fixture({ effect: "allow" });
    f.ctx.app.version = version;
    const cleanup = await setup(f.ctx, { workspace: "fixture" }, f.send);
    await cleanup();
  });
}

test("newer version cannot hide a missing tool interception interface", async () => {
  const f = fixture(); f.ctx.app.version = "2.9.0";
  delete f.ctx.tool.hook;
  await assert.rejects(setup(f.ctx, { workspace: "fixture" }, f.send), /tool.hook/);
});

test("a plugin that cannot start stays and refuses every tool", async () => {
  const folder = mkdtempSync(join(tmpdir(), "firewall-")), path = join(folder, "config.json"), ready = join(folder, "ready.json");
  const before = process.env.CODING_AGENT_FIREWALL_OPENCODE_CONFIG;
  process.env.CODING_AGENT_FIREWALL_OPENCODE_CONFIG = path;
  try {
    for (const config of [JSON.stringify({ workspace: "fixture", ready_path: ready }), "not json"]) {
      writeFileSync(path, config);
      const f = fixture({ effect: "allow" });
      delete f.ctx.session.hook;   // as after an update of OpenCode
      const cleanup = await plugin.setup(f.ctx);
      await assert.rejects(f.hooks["execute.before"]({ sessionID: "s1", messageID: "m1", id: "c1", tool: "shell",
        input: { command: "echo hi" } }), /could not start in this session.*nothing runs/s);
      assert.equal(existsSync(ready), false);   // so the launcher closes OpenCode
      await cleanup();
      delete f.ctx.tool.hook;
      await assert.rejects(plugin.setup(f.ctx));   // no way to refuse: only the launcher can act
    }
  } finally {
    if (before === undefined) delete process.env.CODING_AGENT_FIREWALL_OPENCODE_CONFIG;
    else process.env.CODING_AGENT_FIREWALL_OPENCODE_CONFIG = before;
  }
});

test("in another folder than the one the firewall protects, no tool runs", async () => {
  const f = fixture({ effect: "allow" });
  const ready = join(mkdtempSync(join(tmpdir(), "firewall-")), "ready.json");
  const cleanup = await setup(f.ctx, { workspace: "protected", ready_path: ready }, f.send);
  try {
    // OpenCode goes on without a plugin whose setup fails, so the plugin stays and refuses.
    await assert.rejects(f.hooks["execute.before"]({ sessionID: "s1", messageID: "m1", id: "c1", tool: "shell",
      input: { command: "echo hi" } }), /protects protected.*works in fixture/s);
    assert.equal(f.calls.length, 0);
    assert.equal(existsSync(ready), false);   // the launcher's check before the start still fails
  } finally { await cleanup(); }
});

for (const options of [{ effect: "allow" }, { effect: "deny" }, { reply: "once" },
  { reply: "custom" }, { reply: "reject" }, { reply: "cancel" }, { auto: true }, { fail: true }]) {
  test(`native tool gate ${JSON.stringify(options)}`, async () => {
    const f = fixture(options);
    const cleanup = await setup(f.ctx, { workspace: "fixture" }, f.send);
    try {
      await f.hooks.prompt({ sessionID: "s1", messageID: "m1", prompt: { text: "Read fixture.txt" } });
      const proposed = { sessionID: "s1", messageID: "m2", id: "c1", tool: "read", input: { path: "fixture.txt" } };
      const run = f.hooks["execute.before"](proposed);
      if (options.effect === "deny" || ["reject", "cancel", "custom"].includes(options.reply) || options.auto || options.fail) await assert.rejects(run);
      else await run;
      const answers = f.calls.filter(x => x.operation === "answer");
      assert.equal(answers.length, ["once", "reject"].includes(options.reply) ? 1 : 0);
      assert.deepEqual(proposed.input, { path: "fixture.txt" });
    } finally { await cleanup(); }
  });
}

test("unrecorded/delegated tools are withheld", async () => {
  const f = fixture({ effect: "allow" });
  const cleanup = await setup(f.ctx, { workspace: "fixture" }, f.send);
  try {
    await assert.rejects(f.hooks["execute.before"]({ sessionID: "child", id: "c", input: {} }));
    assert.equal(f.calls.length, 0);
  } finally { await cleanup(); }
});

// OpenCode 2.2.5: the subagent tool starts a child session whose parentID is the root.
function family(f, sessions, answers = {}) {
  f.ctx.session.get = async ({ sessionID }) => sessions[sessionID] ?? {};
  const send = f.send;
  f.send = async data => {
    f.calls.push(data);
    if (data.operation === "subagent") return answers.subagent ?? { effect: "allow" };
    f.calls.pop();
    return send(data);
  };
  return f;
}

test("a subagent's prompt is reported under the root and its calls are reviewed there", async () => {
  const f = family(fixture({ effect: "allow" }), { child: { parentID: "root", agent: "general" } });
  const cleanup = await setup(f.ctx, { workspace: "fixture" }, f.send);
  try {
    await f.hooks.prompt({ sessionID: "root", messageID: "u1", prompt: { text: "Find the config loader" } });
    await f.hooks["execute.before"]({ sessionID: "root", messageID: "m1", id: "spawn", agent: "build",
      tool: "subagent", input: { agent: "general", description: "Look", prompt: "Search src" } });
    await f.hooks.prompt({ sessionID: "child", messageID: "c1",
      prompt: { text: "You are a subagent spawned by another session.\nSearch src" } });
    const started = f.calls.find(x => x.operation === "subagent");
    assert.deepEqual([started.sessionID, started.agent], ["root", { id: "child", type: "general" }]);
    assert.equal(f.calls.filter(x => x.operation === "prompt").length, 1);  // never a user instruction
    await f.hooks["execute.before"]({ sessionID: "child", messageID: "c2", id: "grep1", agent: "general",
      tool: "grep", input: { pattern: "config" } });
    const review = f.calls.filter(x => x.operation === "review").at(-1);
    assert.deepEqual([review.sessionID, review.agent, review.id], ["root", { id: "child", type: "general" }, "grep1"]);
    await f.hooks["execute.after"]({ sessionID: "child", id: "grep1", tool: "grep", input: { pattern: "config" },
      status: "completed", result: "src/config.py" });
    const reported = f.calls.at(-1);
    assert.deepEqual([reported.operation, reported.sessionID, reported.agent.id], ["result", "root", "child"]);
  } finally { await cleanup(); }
});

test("a subagent the firewall refuses cannot start its session", async () => {
  const f = family(fixture({ effect: "allow" }), { child: { parentID: "root", agent: "general" } },
    { subagent: { effect: "deny", reason: "This subagent was not started through a firewall-reviewed delegation" } });
  const cleanup = await setup(f.ctx, { workspace: "fixture" }, f.send);
  try {
    await f.hooks.prompt({ sessionID: "root", messageID: "u1", prompt: { text: "Find the config loader" } });
    await assert.rejects(f.hooks.prompt({ sessionID: "child", messageID: "c1", prompt: { text: "Search" } }),
      /firewall-reviewed delegation/);
  } finally { await cleanup(); }
});

test("a subagent's approval form opens in the root session for the human", async () => {
  const f = family(fixture({ reply: "once" }), { child: { parentID: "root", agent: "general" } });
  const asked = [];
  const list = f.ctx.tool.list;
  f.ctx.tool.list = async () => (await list()).map(tool => ({ ...tool, execute: async (input, context) => {
    asked.push(context); return tool.execute(input, context);
  } }));
  // The delegation itself passes review; the subagent's read needs the human.
  const send = async data => (data.operation === "review" && data.tool === "subagent" ? { effect: "allow" } : f.send(data));
  const cleanup = await setup(f.ctx, { workspace: "fixture" }, send);
  try {
    await f.hooks.prompt({ sessionID: "root", messageID: "u1", prompt: { text: "Read fixture.txt" } });
    await f.hooks["execute.before"]({ sessionID: "root", messageID: "m1", id: "spawn", agent: "build",
      tool: "subagent", input: { agent: "general", description: "Read", prompt: "Read fixture.txt" } });
    await f.hooks.prompt({ sessionID: "child", messageID: "c1", prompt: { text: "Read fixture.txt" } });
    await f.hooks["execute.before"]({ sessionID: "child", messageID: "c2", id: "read1", agent: "general",
      tool: "read", input: { path: "fixture.txt" } });
    assert.deepEqual([asked[0].sessionID, asked[0].agent, asked[0].messageID], ["root", "build", "m1"]);
    const answer = f.calls.find(x => x.operation === "answer");
    assert.equal(answer.sessionID, "root");
  } finally { await cleanup(); }
});

test("a subagent session nested deeper than the bound is refused", async () => {
  const sessions = Object.fromEntries(Array.from({ length: 12 }, (_, i) => [`s${i + 1}`, { parentID: `s${i}` }]));
  const f = family(fixture({ effect: "allow" }), sessions);
  const cleanup = await setup(f.ctx, { workspace: "fixture" }, f.send);
  try {
    await assert.rejects(f.hooks.prompt({ sessionID: "s12", messageID: "x", prompt: { text: "deep" } }), /nesting/);
  } finally { await cleanup(); }
});

test("a timed-out waiter cannot let later tools overtake a live review", async t => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const f = fixture({ effect: "allow" });
  let release, started, active = 0, peak = 0;
  const entered = new Promise(resolve => { started = resolve; });
  const held = new Promise(resolve => { release = resolve; });
  const seen = [];
  const send = async data => {
    if (data.operation !== "review") return f.send(data);
    seen.push(data.id); active++; peak = Math.max(peak, active);
    try {
      if (data.id === "first") { started(); await held; }
      return await f.send(data);
    } finally { active--; }
  };
  // A finite approval timeout keeps the bounded queue.
  const cleanup = await setup(f.ctx, { workspace: "fixture", approval_timeout: 90 }, send);
  try {
    await f.hooks.prompt({ sessionID: "s", messageID: "u", prompt: { text: "Read fixture.txt" } });
    const event = id => ({ sessionID: "s", messageID: "m", id, tool: "read", input: { path: "fixture.txt" } });
    const first = f.hooks["execute.before"](event("first"));
    await entered;
    const expired = assert.rejects(f.hooks["execute.before"](event("expired")), /queue expired/);
    t.mock.timers.tick(275000);
    await expired;
    const third = f.hooks["execute.before"](event("third"));
    await Promise.resolve(); await Promise.resolve();
    assert.deepEqual(seen, ["first"]);
    release();
    await Promise.all([first, third]);
    assert.deepEqual(seen, ["first", "third"]);
    assert.equal(peak, 1);
  } finally { release(); await cleanup(); }
});

test("unlimited approval waits: queued tools do not expire and a null deadline never expires", async t => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const f = fixture({ effect: "allow" });
  let release, started;
  const entered = new Promise(resolve => { started = resolve; });
  const held = new Promise(resolve => { release = resolve; });
  const seen = [];
  const send = async data => {
    if (data.operation !== "review") return f.send(data);
    seen.push(data.id);
    if (data.id === "first") { started(); await held; }
    return { ...(await f.send(data)), deadline: null };
  };
  const cleanup = await setup(f.ctx, { workspace: "fixture", approval_timeout: null }, send);
  try {
    await f.hooks.prompt({ sessionID: "s", messageID: "u", prompt: { text: "Read fixture.txt" } });
    const event = id => ({ sessionID: "s", messageID: "m", id, tool: "read", input: { path: "fixture.txt" } });
    const first = f.hooks["execute.before"](event("first"));
    await entered;
    const queued = f.hooks["execute.before"](event("queued"));
    t.mock.timers.tick(10 * 275000);  // Far beyond the bounded queue limit.
    await Promise.resolve(); await Promise.resolve();
    assert.deepEqual(seen, ["first"]);
    release();
    await Promise.all([first, queued]);
    assert.deepEqual(seen, ["first", "queued"]);
  } finally { release(); await cleanup(); }
});

test("oversized exact action is withheld without opening an incomplete form", async () => {
  const f = fixture();
  const cleanup = await setup(f.ctx, { workspace: "fixture" }, f.send);
  try {
    await f.hooks.prompt({ sessionID: "s", messageID: "u", prompt: { text: "Read fixture.txt" } });
    await assert.rejects(f.hooks["execute.before"]({ sessionID: "s", messageID: "m", id: "c", tool: "read",
      input: { path: "x".repeat(65000) } }), /display limit/);
    assert.equal(f.calls.at(-1).operation, "cancel");
    assert.equal(f.calls.some(x => x.operation === "answer"), false);
  } finally { await cleanup(); }
});

test("tools called by a script are actions of their own, and their results belong to them", async () => {
  const f = fixture({ effect: "allow" });
  const cleanup = await setup(f.ctx, { workspace: "fixture" }, f.send);
  const event = (tool, input, extra = {}) => ({ sessionID: "s1", messageID: "m2", id: "c1", tool, input, ...extra });
  const ids = operation => f.calls.filter(x => x.operation === operation).map(x => x.id);
  try {
    await f.hooks.prompt({ sessionID: "s1", messageID: "m1", prompt: { text: "Add two notes" } });
    await f.hooks["execute.before"](event("execute", { code: "..." }));
    await f.hooks["execute.before"](event("notes_add", { text: "a" }));
    await f.hooks["execute.before"](event("notes_add", { text: "b" }));
    const done = { status: "completed", result: "ok" };
    await f.hooks["execute.after"](event("notes_add", { text: "b" }, done));
    await f.hooks["execute.after"](event("notes_add", { text: "a" }, done));
    await f.hooks["execute.after"](event("execute", { code: "..." }, done));
    assert.deepEqual(ids("review"), ["c1", "c1.1", "c1.2"]);
    assert.deepEqual(ids("result"), ["c1.2", "c1.1", "c1"]);
    // Once the script has ended, its ID is an old one again, which the firewall refuses as a repetition.
    await f.hooks["execute.before"](event("notes_add", { text: "c" }));
    await f.hooks["execute.before"](event("execute", { code: "..." }, { sessionID: "s1" }));
    assert.deepEqual(ids("review").slice(3), ["c1", "c1"]);
  } finally { await cleanup(); }
});

test("the third answer is offered only when the firewall says so", async () => {
  for (const [offered, answer, reply] of [[true, "Approve every time in this session", "session"],
    [false, "Approve every time in this session", undefined], [true, "Approve once", "once"]]) {
    const f = fixture();
    let labels;
    f.ctx.tool.list = async () => [{ name: "question", execute: async input => {
      labels = input.questions[0].options.map(x => x.label);
      return { output: { answers: [[answer]] } };
    } }];
    const send = async data => {
      if (data.operation === "answer") { f.calls.push(data); return { effect: "allow" }; }
      return { ...await f.send(data), session_choice: offered };
    };
    const cleanup = await setup(f.ctx, { workspace: "fixture" }, send);
    try {
      await f.hooks.prompt({ sessionID: "s1", messageID: "m1", prompt: { text: "Run the tests" } });
      const run = f.hooks["execute.before"]({ sessionID: "s1", messageID: "m2", id: "c1", tool: "shell", input: { command: "npm test" } });
      if (reply) await run; else await assert.rejects(run);
      assert.equal(labels.length, offered ? 3 : 2);
      assert.equal(f.calls.find(x => x.operation === "answer")?.reply, reply);
    } finally { await cleanup(); }
  }
});

test("the whole action can be read page by page before the answer, and reading answers nothing", async () => {
  const SHOW = "Show the whole action", NEXT = "Next part", BACK = "Back to the question";
  for (const [last, reply] of [["Approve once", "once"], ["Deny", "reject"]]) {
    const f = fixture(), shown = [];
    const answers = [SHOW, NEXT, BACK, SHOW, NEXT, last];
    f.ctx.tool.list = async () => [{ name: "question", execute: async input => {
      shown.push([input.questions[0].question, input.questions[0].options.map(x => x.label)]);
      return { output: { answers: [[answers[shown.length - 1]]] } };
    } }];
    const send = async data => {
      if (data.operation === "answer") { f.calls.push(data); return { effect: reply === "once" ? "allow" : "deny", reason: "no" }; }
      return { ...await f.send(data), question: "Q", parts: ["one", "two"] };
    };
    const cleanup = await setup(f.ctx, { workspace: "fixture" }, send);
    try {
      await f.hooks.prompt({ sessionID: "s1", messageID: "m1", prompt: { text: "Go" } });
      const run = f.hooks["execute.before"]({ sessionID: "s1", messageID: "m2", id: "c1", tool: "shell", input: { command: "x" } });
      if (reply === "once") await run; else await assert.rejects(run);
      assert.deepEqual(shown.map(x => x[0]), ["Q", "one", "two", "Q", "one", "two"]);
      assert.deepEqual(shown[0][1], ["Deny", "Approve once", SHOW]);
      // Enter turns the page; it never decides.
      assert.deepEqual(shown[1][1], [NEXT, "Deny", "Approve once"]);
      assert.deepEqual(shown[2][1], [BACK, "Deny", "Approve once"]);
      assert.deepEqual(f.calls.filter(x => x.operation === "answer").map(x => x.reply), [reply]);
    } finally { await cleanup(); }
  }
});

test("an answer that was not offered is no answer", async () => {
  const f = fixture();
  f.ctx.tool.list = async () => [{ name: "question", execute: async () => ({ output: { answers: [["Next part"]] } }) }];
  const cleanup = await setup(f.ctx, { workspace: "fixture" }, f.send);
  try {
    await f.hooks.prompt({ sessionID: "s1", messageID: "m1", prompt: { text: "Go" } });
    await assert.rejects(f.hooks["execute.before"]({ sessionID: "s1", messageID: "m2", id: "c1", tool: "shell", input: {} }), /invalid answer/);
  } finally { await cleanup(); }
});
