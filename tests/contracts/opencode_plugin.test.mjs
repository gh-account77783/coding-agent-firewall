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
      assert.equal(answers.length, ["once", "reject", "custom"].includes(options.reply) ? 1 : 0);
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
