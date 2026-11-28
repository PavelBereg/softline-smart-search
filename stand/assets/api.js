const demoApiOrigin = "https://pavelbereg-softline-demo-2026.loca.lt";
function catalogFetch(path, options = {}) {
  const headers = new Headers(options.headers);
  headers.set("Bypass-Tunnel-Reminder", "true");
  return fetch(new URL(path, demoApiOrigin), {...options, headers, credentials: "omit"});
}
