import { test } from "node:test";
import assert from "node:assert/strict";
import { setup } from "../../src/coding_agent_firewall_proxy/harnesses/opencode/plugin/tui.mjs";

const form = { id: "f1", sessionID: "s1", fields: [{ title: "Firewall approval",
  description: "Firewall approval batch1. Exact action" }] };
const tick = () => new Promise(resolve => setImmediate(resolve));
function fixture(initial = []) {
  let listener, cached = [], valid = true, server = initial, fetches = 0, stopped = false;
  const ctx = { app: { version: "2.2.5" }, location: { directory: "fixture" },
    client: { form: { list: async () => ({ data: initial }) } },
    data: { listen: callback => { listener = callback; return () => { stopped = true; }; },
      session: { form: {
        invalidate() { valid = false; },
        async sync() { if (!valid) { fetches++; cached = [...server]; valid = true; } },
        list() { return cached; },
        // The display adapter must never answer native forms.
        reply() { assert.fail("TUI adapter answered a form"); },
        cancel() { assert.fail("TUI adapter canceled a form"); },
      } } }, ui: { toast: { show() { assert.fail("unexpected error"); } } },
  };
  return { ctx, emit: event => listener({ details: event }), server: value => { server = value; },
    get cached() { return cached; }, get fetches() { return fetches; }, get stopped() { return stopped; } };
}

test("unlocated form refreshes an already cached empty list through official API", async () => {
  const f = fixture();
  const cleanup = await setup(f.ctx, { workspace: "fixture" });
  f.server([form]);
  f.emit({ type: "form.created", data: { form } });
  await tick();
  assert.deepEqual(f.cached, [form]);
  assert.equal(f.fetches, 1);
  cleanup();
  assert.equal(f.stopped, true);
});

test("settlement during a stale refresh queues a fresh read and leaves no ghost", async () => {
  const f = fixture();
  let finish, reads = 0;
  const sync = f.ctx.data.session.form.sync;
  f.ctx.data.session.form.sync = async (...args) => {
    if (++reads === 1) await new Promise(resolve => { finish = resolve; });
    return sync(...args);
  };
  const cleanup = await setup(f.ctx, { workspace: "fixture" });
  f.server([form]);
  f.emit({ type: "form.created", data: { form } });
  f.server([]);
  f.emit({ type: "form.cancelled", data: { id: form.id } });
  finish();
  await tick();
  assert.equal(reads, 2);
  assert.deepEqual(f.cached, []);
  cleanup();
});

test("startup recovers a pending form without an event; unrelated forms ignored", async () => {
  const f = fixture([form]);
  const cleanup = await setup(f.ctx, { workspace: "fixture" });
  assert.deepEqual(f.cached, [form]);
  f.emit({ type: "form.created", data: { form: { ...form, fields: [] } } });
  f.emit({ type: "form.created", data: { form: { ...form, sessionID: "global" } } });
  await tick();
  assert.equal(f.fetches, 1);
  cleanup();
});

test("wrong native version or workspace cannot register the TUI adapter", async () => {
  const f = fixture();
  await assert.rejects(setup(f.ctx, { workspace: "other" }));
  f.ctx.app.version = "other";
  await assert.rejects(setup(f.ctx, { workspace: "fixture" }));
});
