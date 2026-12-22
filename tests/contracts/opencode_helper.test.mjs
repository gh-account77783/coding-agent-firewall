import { test } from "node:test";
import assert from "node:assert/strict";
import { mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { helper } from "../../src/coding_agent_firewall_proxy/harnesses/opencode/plugin/index.mjs";

// A stand-in for the Python process: it answers with its own process id, so a test sees which process answered.
const program = `
import { createInterface } from "node:readline";
if (!process.argv.includes("--serve")) process.exit(3);
const answer = (request, result) => process.stdout.write(JSON.stringify({ request, result }) + "\\n");
for await (const line of createInterface({ input: process.stdin })) {
  const { request, event } = JSON.parse(line);
  if (event.do === "die") process.exit(1);
  if (event.do === "hang") continue;
  if (event.do === "garbage") { process.stdout.write("garbage\\n"); continue; }
  if (event.do === "strange") { answer(request, { effect: "maybe" }); continue; }
  if (event.do === "other") { answer(request + 1000, { effect: "allow" }); continue; }
  if (event.do === "flood") { process.stdout.write("x".repeat(3 * 1024 * 1024)); continue; }
  setTimeout(() => answer(request, { effect: "allow", pid: process.pid, saw: event.text }), event.wait ?? 0);
}`;

function start(deadline) {
  const path = join(mkdtempSync(join(tmpdir(), "firewall-helper-")), "bridge.mjs");
  writeFileSync(path, program);
  return helper({ bridge: [process.execPath, path], path: "config.json" }, deadline);
}

test("one process answers every event, each with its own answer", async () => {
  const send = start();
  const [slow, fast] = await Promise.all([send({ text: "first ü", wait: 200 }), send({ text: "second" })]);
  assert.equal(slow.saw, "first ü");
  assert.equal(fast.saw, "second");
  assert.equal((await send({ text: "third" })).pid, slow.pid);
  send.close();
});

for (const failure of ["die", "garbage", "strange", "other", "flood", "hang"]) {
  test(`after "${failure}" everything waiting is withheld and the next event starts afresh`, async () => {
    const send = start(failure === "hang" ? 700 : undefined);
    const before = await send({});
    const waiting = send({ wait: 60000 });
    const failed = send({ do: failure });
    const results = await Promise.allSettled([waiting, failed]);
    assert.deepEqual(results.map(result => result.status), ["rejected", "rejected"]);
    assert.match(results[1].reason.message, /withheld/);
    const after = await send({});
    assert.equal(after.effect, "allow");
    assert.notEqual(after.pid, before.pid);
    send.close();
  });
}

test("a program that cannot start withholds the action", async () => {
  const send = helper({ bridge: [join(tmpdir(), "no-such-program")], path: "x" });
  await assert.rejects(send({}), /withheld/);
});
