import { test } from "node:test";
import assert from "node:assert/strict";
import { choiceForms, presentChoiceForms } from "../../src/coding_agent_firewall_proxy/harnesses/opencode/plugin/choice-form.mjs";

const tick = () => new Promise(resolve => setImmediate(resolve));
const question = { question: "Exact pending action JSON", options: [
  { label: "Deny", description: "Withhold" }, { label: "Approve once", description: "Release once" },
] };
const action = { sessionID: "s1", messageID: "m1", id: "call1", agent: "build" };
function fixture() {
  let handlers, next;
  const queued = [];
  const ctx = { rpc: { register: async (definition, supplied) => {
    assert.deepEqual(Object.keys(definition.methods), ["pending"]);
    handlers = supplied;
    return { events: { emit: async () => {} }, dispose: async () => {} };
  } }, permission: { assert: async () => {} },
  event: { subscribe({ signal }) {
    return { [Symbol.asyncIterator]() { return this; }, next() {
      if (signal.aborted) return Promise.resolve({ done: true });
      if (queued.length) return Promise.resolve({ value: queued.shift(), done: false });
      return new Promise(resolve => { next = resolve;
        signal.addEventListener("abort", () => resolve({ done: true }), { once: true });
      });
    } };
  } } };
  return { ctx, pending: () => handlers.pending({}), emit(value) {
    if (next) { const resolve = next; next = undefined; resolve({ value, done: false }); }
    else queued.push(value);
  } };
}

for (const response of ["Approve once", "Deny", "cancel"]) test(`choice form native response: ${response}`, async () => {
  const f = fixture(), presenter = await choiceForms(f.ctx), controller = new AbortController();
  const waiting = presenter.ask(question, action, controller.signal);
  const outcome = response === "cancel" ? assert.rejects(waiting, /dismissed/) : waiting;
  await tick();
  const [form] = await f.pending();
  assert.equal(form.fields[0].custom, false);
  assert.deepEqual(form.fields[0].options.map(x => x.value), ["Deny", "Approve once"]);
  assert.equal(form.fields[0].default, undefined); // no pre-authorized default
  f.emit({ type: "form.created", data: { form } });
  // A different session or an uncreated ID cannot release this proposal.
  f.emit({ type: "form.replied", data: { id: form.id, sessionID: "other", answer: { decision: "Approve once" } } });
  f.emit({ type: "form.replied", data: { id: "other", sessionID: "s1", answer: { decision: "Approve once" } } });
  f.emit({ type: response === "cancel" ? "form.cancelled" : "form.replied",
    data: { id: form.id, sessionID: "s1", answer: { decision: response } } });
  const result = await outcome;
  if (response !== "cancel") assert.deepEqual(result.output.answers, [[response]]);
  assert.deepEqual(await f.pending(), []);
  await presenter.dispose();
});

test("altered form and withdrawn approval never produce an affirmative answer", async () => {
  for (const change of ["fields", "aborted"]) {
    const f = fixture(), presenter = await choiceForms(f.ctx), controller = new AbortController();
    const rejected = assert.rejects(presenter.ask(question, action, controller.signal));
    await tick();
    const [form] = await f.pending();
    if (change === "aborted") controller.abort();
    else f.emit({ type: "form.created", data: { form: { ...form,
      fields: [{ ...form.fields[0], custom: true }] } } });
    await rejected;
    assert.deepEqual(await f.pending(), []);
    await presenter.dispose();
  }
});

test("native hard question deny prevents form creation", async () => {
  const f = fixture(), presenter = await choiceForms(f.ctx);
  f.ctx.permission.assert = async () => { throw new Error("Native DENY"); };
  await assert.rejects(presenter.ask(question, action, new AbortController().signal), /Native DENY/);
  assert.deepEqual(await f.pending(), []);
  await presenter.dispose();
});

test("TUI uses native create/cancel only; RPC has no approval method", async () => {
  let changed, forms = [{ id: "frm_test", sessionID: "s1", fields: [{ custom: false }] }];
  const created = [], canceled = [];
  const ctx = { location: { directory: "fixture" }, ui: { toast: { show() { assert.fail("unexpected error"); } } },
    client: { rpc: () => ({ pending: async () => forms,
      events: { on(name, callback) { changed = callback; return () => {}; } } }),
    session: { form: { create: async input => { created.push(input); },
      get: async () => ({ state: { status: "pending" } }),
      cancel: async input => { canceled.push(input); },
      reply() { assert.fail("TUI must never auto-answer a form"); },
    } } } };
  const cleanup = await presentChoiceForms(ctx);
  assert.deepEqual(created, forms);
  forms = [];
  changed();
  await tick();
  assert.deepEqual(canceled, [{ sessionID: "s1", formID: "frm_test" }]);
  await cleanup();
});
