(() => {
  "use strict";
  const script = document.currentScript;
  const mount = document.querySelector(script.dataset.target || "#softline-search");
  if (!mount || mount.querySelector("iframe[data-softline]")) return;

  const endpoint = new URL("./embed.html", script.src);
  endpoint.searchParams.set("parent_origin", location.origin);
  if (script.dataset.query) endpoint.searchParams.set("q", script.dataset.query);

  const frame = document.createElement("iframe");
  frame.dataset.softline = "";
  frame.src = endpoint.href;
  frame.title = "Поиск по каталогу Softline";
  frame.width = "100%";
  frame.height = "640";
  frame.style.display = "block";
  frame.style.border = "0";

  const events = new AbortController();
  window.addEventListener("message", (event) => {
    const { source, type, detail } = event.data || {};
    if (event.origin !== endpoint.origin || event.source !== frame.contentWindow
      || source !== "softline-search" || !detail) return;

    if (type === "resize" && Number.isFinite(detail.height)) {
      frame.height = String(Math.max(190, Math.min(2400, Math.round(detail.height))));
    } else if (type === "impression" || type === "product-click") {
      mount.dispatchEvent(new CustomEvent("softline-search:" + type, { bubbles: true, detail }));
    }
  }, { signal: events.signal });

  let frameQueued = false;
  window.addEventListener("scroll", () => {
    if (frameQueued) return;
    frameQueued = true;
    requestAnimationFrame(() => {
      frameQueued = false;
      if (!frame.isConnected || frame.getBoundingClientRect().bottom > window.innerHeight + 160) return;
      frame.contentWindow?.postMessage({ source: "softline-search-host", type: "load-more" }, endpoint.origin);
    });
  }, { passive: true, signal: events.signal });

  const cleanup = new MutationObserver(() => {
    if (frame.isConnected) return;
    events.abort();
    cleanup.disconnect();
  });
  mount.append(frame);
  cleanup.observe(document.body, { childList: true, subtree: true });
})();
