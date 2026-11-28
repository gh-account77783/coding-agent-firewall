import { test } from "node:test";
import assert from "node:assert/strict";
import { setup } from "../../src/coding_agent_firewall_proxy/harnesses/opencode/plugin/index.mjs";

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
        assert.match(question.question, /Supervisor recommendation: BLOCK/);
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
    t.mock.timers.tick(215000);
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
    t.mock.timers.tick(10 * 215000);  // Far beyond the bounded queue limit.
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
