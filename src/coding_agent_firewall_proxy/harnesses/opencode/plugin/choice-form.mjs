// Official server events + portable plugin RPC + native session.form API.
// RPC exposes pending presentation data only; it cannot submit an approval.
import { randomUUID } from "node:crypto";
import { isDeepStrictEqual } from "node:util";

export const choiceFormRpc = {
  id: "coding-agent-firewall-forms",
  methods: { pending: {
    input: { type: "object", additionalProperties: false },
    output: { type: "array", items: { type: "object" } },
  } },
  events: { changed: { schema: { type: "object", additionalProperties: false } } },
};

export async function choiceForms(ctx) {
  const pending = new Map();
  const controller = new AbortController();
  let stopped = false;
  const registration = await ctx.rpc.register(choiceFormRpc, {
    pending: async () => [...pending.values()].map(item => item.form),
  });
  const changed = () => registration.events.emit("changed", {}).catch(() => {});
  const events = (async () => {
    try {
      for await (const event of ctx.event.subscribe({
        types: ["form.created", "form.replied", "form.cancelled"], signal: controller.signal,
      })) {
        const item = pending.get(event.data.form?.id ?? event.data.id);
        if (!item) continue;
        if (event.type === "form.created") {
          const form = event.data.form;
          item.created = form.sessionID === item.form.sessionID &&
            form.title === item.form.title && isDeepStrictEqual(form.fields, item.form.fields);
          if (!item.created) item.reject(new Error("Native firewall form changed; action withheld"));
        } else if (event.data.sessionID === item.form.sessionID) {
          if (event.type === "form.cancelled") item.reject(Object.assign(new Error("Native firewall form dismissed"), { code: "dismissed" }));
          else if (item.created) item.resolve({ output: {
            answers: [[event.data.answer?.decision]],
          } });
        }
      }
      if (!stopped) throw new Error("Native firewall form event stream ended");
    } catch (error) {
      for (const item of pending.values()) item.reject(error);
      if (!stopped) stopped = true;
    }
  })();
  return {
    async ask(question, event, signal) {
      if (stopped || signal.aborted) throw new Error("Native firewall form unavailable");
      // Preserve native hard question restrictions. The existing scoped
      // permission hook permits only this independent firewall form's ask.
      await ctx.permission.assert({ action: "question", resources: ["*"],
        sessionID: event.sessionID, agent: event.agent,
        source: { type: "tool", messageID: event.messageID, id: event.id } });
      if (signal.aborted) throw new Error("Native firewall form canceled");
      const form = { id: "frm_firewall_" + randomUUID().replaceAll("-", ""),
        sessionID: event.sessionID, title: "Firewall approval",
        fields: [{ key: "decision", title: "Firewall approval", description: question.question,
          type: "string", required: true, custom: false,
          options: question.options.map(option => ({ value: option.label, ...option })) }],
      };
      let abort;
      try {
        return await new Promise((resolve, reject) => {
          pending.set(form.id, { form, resolve, reject, created: false });
          abort = () => reject(new Error("Native firewall form canceled"));
          signal.addEventListener("abort", abort, { once: true });
          if (signal.aborted) abort();
          void changed();
        });
      } finally {
        signal.removeEventListener("abort", abort);
        pending.delete(form.id);
        await changed();
      }
    },
    async dispose() {
      stopped = true;
      for (const item of pending.values()) item.reject(new Error("Firewall plugin unloaded"));
      pending.clear();
      controller.abort();
      await events;
      await registration.dispose();
    },
  };
}

export async function presentChoiceForms(ctx) {
  const rpc = ctx.client.rpc(choiceFormRpc);
  const created = new Map();
  let disposed = false, dirty = false, job;
  const reconcile = () => {
    dirty = true;
    if (job) return job;
    job = (async () => {
      while (dirty && !disposed) {
        dirty = false;
        const forms = await rpc.pending({}, { location: ctx.location });
        if (disposed) break;
        const active = new Set(forms.map(form => form.id));
        for (const [id, sessionID] of created) if (!active.has(id)) {
          const state = await ctx.client.session.form.get({ sessionID, formID: id });
          if (state.state.status === "pending")
            await ctx.client.session.form.cancel({ sessionID, formID: id });
          created.delete(id);
        }
        for (const form of forms) if (!created.has(form.id)) {
          // Official native forms support custom:false; the built-in question
          // tool in this pin unconditionally sets custom:true instead.
          await ctx.client.session.form.create(form, { location: ctx.location });
          created.set(form.id, form.sessionID);
        }
      }
    })().finally(() => { job = undefined; });
    return job;
  };
  const failed = error => {
    if (!disposed) ctx.ui.toast.show({ title: "Firewall form unavailable",
      message: String(error), variant: "error" });
  };
  const stop = rpc.events.on("changed", () => { void reconcile().catch(failed); });
  try { await reconcile(); } catch (error) { disposed = true; stop(); throw error; }
  return async () => {
    disposed = true;
    stop();
    await job?.catch(() => {});
    for (const [formID, sessionID] of created)
      await ctx.client.session.form.cancel({ sessionID, formID }).catch(() => {});
    created.clear();
  };
}
