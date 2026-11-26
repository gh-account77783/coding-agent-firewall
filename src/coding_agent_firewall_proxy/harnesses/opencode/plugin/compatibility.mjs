// Check only the interfaces this adapter uses. Versions remain diagnostic data.
export function requireSurface(ctx, config, paths, surface) {
  if (!ctx.app?.version || ctx.location?.directory !== config.workspace)
    throw new Error(`Firewall ${surface}: missing runtime identity or workspace mismatch`);
  for (const path of paths) {
    const value = path.split(".").reduce((object, key) => object?.[key], ctx);
    if (typeof value !== "function")
      throw new Error(`Firewall ${surface}: required native interface ${path} is unavailable`);
  }
}
