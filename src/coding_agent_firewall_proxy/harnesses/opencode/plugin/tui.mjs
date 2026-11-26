// Official OpenCode 2.2.5 TUI API only. Rendering and answers stay native.
// SDK-invoked questions can emit form.created without a location; this pin's
// client ignores that event. Invalidate before sync: sync alone caches an empty
// list and will not fetch again. Never mutate the host's store or submit answers.
import { appendFileSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { presentChoiceForms } from "./choice-form.mjs";
import { requireSurface } from "./compatibility.mjs";

export async function setup(ctx, config) {
  requireSurface(ctx, config, ["data.listen", "data.session.form.invalidate", "data.session.form.sync",
    "client.form.list", "ui.toast.show"], "TUI");
  if (config.native_choice_forms)
    requireSurface(ctx, config, ["client.rpc", "client.session.form.get", "client.session.form.create",
      "client.session.form.cancel"], "TUI approval forms");
  let disposed = false;
  const tracked = new Map(), refreshing = new Map();
  const log = phase => {
    if (config.directory) appendFileSync(join(config.directory, "backend.log"),
      `${new Date().toISOString()} INFO native_tui phase=${phase}\n`);
  };
  const owned = form => form?.sessionID && form.sessionID !== "global" &&
    form.fields?.some(field => field.title === "Firewall approval" &&
      field.description?.startsWith("Firewall approval "));
  const failed = error => {
    log("refresh_failed");
    if (!disposed) ctx.ui.toast.show({ title: "Firewall approval display unavailable",
      message: String(error), variant: "error" });
  };
  const refresh = sessionID => {
    const active = refreshing.get(sessionID);
    if (active) { active.dirty = true; return active.promise; }
    const state = { dirty: true };
    refreshing.set(sessionID, state);
    state.promise = (async () => {
      // A reply/cancel during an older fetch requires one fresh fetch afterward.
      // OpenCode owns the projection, including removal of settled forms.
      while (state.dirty && !disposed) {
        state.dirty = false;
        ctx.data.session.form.invalidate(sessionID, ctx.location);
        await ctx.data.session.form.sync(sessionID, ctx.location);
      }
      log("forms_refreshed");
    })().finally(() => refreshing.delete(sessionID));
    return state.promise;
  };
  const stop = ctx.data.listen(({ details: event }) => {
    if (disposed) return;
    if (event.type === "form.created" && owned(event.data.form)) {
      const form = event.data.form;
      tracked.set(form.id, form.sessionID);
      void refresh(form.sessionID).catch(failed);
    } else if (["form.replied", "form.cancelled"].includes(event.type) && tracked.has(event.data.id)) {
      const sessionID = tracked.get(event.data.id);
      tracked.delete(event.data.id);
      void refresh(sessionID).catch(failed);
    }
  });
  let stopChoices;
  try {
    if (config.native_choice_forms) stopChoices = await presentChoiceForms(ctx);
    // Startup/reconnect can miss live events. Read pending native forms once;
    // this does not create, answer or approve any form.
    const response = await ctx.client.form.list({ location: ctx.location });
    for (const form of response.data ?? response) if (owned(form)) {
      tracked.set(form.id, form.sessionID);
      await refresh(form.sessionID);
    }
    log("ready");
  } catch (error) { stop(); disposed = true; await stopChoices?.(); throw error; }
  return async () => { disposed = true; stop(); tracked.clear(); await stopChoices?.(); };
}

export default {
  id: "coding-agent-firewall-tui",
  async setup(ctx) {
    const config = JSON.parse(readFileSync(process.env.CODING_AGENT_FIREWALL_OPENCODE_CONFIG, "utf8"));
    return setup(ctx, config);
  },
};
