"use strict";

const $ = (id) => document.getElementById(id);
const form = $("search-form");
const queryField = $("query");
const grid = $("product-grid");
const statusLine = $("status");
const snapshot = $("snapshot");
const dialog = $("integration-dialog");
const params = new URLSearchParams(location.search);
const embedded = document.body.dataset.embed === "true";
const currencyFormatter = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 2 });
let parentOrigin = null;
let pending = null;
let activeQuery = "";
let activeView = "catalog";
let cursor = null;
let currentSearchId = null;
let paging = false;
let feedGeneration = 0;
let displayedTotal = 0;
let displayedDirect = 0;
let hasAlternatives = false;
const more = $("catalog-more");
const loadMore = $("load-more");
const moreStatus = $("more-status");

if (embedded && window.parent !== window) {
  const source = params.get("parent_origin") || document.referrer;
  try {
    const url = new URL(source);
    if (["http:", "https:"].includes(url.protocol)) parentOrigin = url.origin;
  } catch {
    // The compact view also works as a standalone page.
  }
}

function publish(type, detail) {
  if (parentOrigin) {
    window.parent.postMessage({ source: "softline-search", type, detail }, parentOrigin);
  }
}

if (parentOrigin) {
  const main = document.querySelector("main");
  const resizer = new ResizeObserver(() => {
    publish("resize", { height: Math.ceil(main.getBoundingClientRect().height) });
  });
  resizer.observe(main);
}

function create(tag, className, content) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (content) node.textContent = content;
  return node;
}

function verifiedUrl(value, host) {
  if (!value) return null;
  try {
    const url = new URL(value);
    return url.protocol === "https:" && url.hostname === host ? url.href : null;
  } catch {
    return null;
  }
}

function publicPriceSource(value) {
  try {
    const url = new URL(value);
    return url.protocol === "https:" && url.hostname.includes(".")
      && !url.username && !url.password ? url.href : null;
  } catch {
    return null;
  }
}

function formatPrice(value, currency) {
  const suffix = ["RUB", "RUR"].includes(currency) ? "₽" : currency;
  return currencyFormatter.format(value) + "\u00a0" + suffix;
}

function productName(product) {
  return product.display_title || product.title;
}

async function showProductImage(media, product, fallback) {
  if (!verifiedUrl(product.image_url, "img.softline.com")) return;

  const url = new URL("/image", demoApiOrigin);
  url.searchParams.set("sku", product.sku);
  try {
    const response = await catalogFetch(url);
    if (!response.ok) return;
    const photo = await response.blob();
    if (!media.isConnected) return;
    const source = URL.createObjectURL(photo);
    const image = create("img");
    image.alt = "";
    image.decoding = "async";
    image.addEventListener("load", () => {
      URL.revokeObjectURL(source);
      fallback.replaceWith(image);
    }, { once: true });
    image.addEventListener("error", () => URL.revokeObjectURL(source), { once: true });
    image.src = source;
  } catch {
    // The product remains usable when a photo cannot be loaded.
  }
}

function externalLink(url, label, className) {
  const link = create("a", className, label);
  link.href = url;
  link.target = "_blank";
  link.rel = "noopener";
  return link;
}

function productCard(product, { searchId, position, relation, onAsk } = {}) {
  const card = create("article", "product");
  card.dataset.role = product.role;
  const name = productName(product);
  const productPage = new URL(location.href);
  productPage.searchParams.set("product", product.sku);

  function openDetails(trigger) {
    if (searchId) publish("product-click", { searchId, sku: product.sku, role: product.role, position });
    document.dispatchEvent(new CustomEvent("catalog-detail", { detail: { sku: product.sku, trigger } }));
  }

  function detailLink(className, text) {
    const link = create("a", className, text);
    link.href = productPage.href;
    link.setAttribute("aria-label", "Подробнее о товаре " + name);
    link.addEventListener("click", (event) => {
      if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
      event.preventDefault();
      openDetails(link);
    });
    return link;
  }

  const media = detailLink("product-media");
  media.tabIndex = -1;
  const fallback = create("span", "product-placeholder", product.vendor || "Товар каталога");
  media.append(fallback);
  void showProductImage(media, product, fallback);
  const source = verifiedUrl(relation?.source, "astra.ru");
  const tag = { alternative: "Альтернатива", browse: "Из каталога" }[product.role];
  if (!relation && tag) media.append(create("span", "product-tag " + product.role, tag));
  if (product.discount_percent != null) {
    media.append(create("span", "product-discount", product.discount_percent > 0
      ? "−" + product.discount_percent + "%" : "Цена снижена"));
  }

  const body = create("div", "product-body");
  const category = product.display_category || product.vendor;
  const heading = create(relation ? "h4" : "h3", "product-name");
  const detail = create("button", "product-title-button", name);
  detail.type = "button";
  detail.addEventListener("click", () => openDetails(detail));
  heading.append(detail);
  body.append(create("p", "product-vendor", category), heading);
  if (!relation && product.highlights?.length) {
    body.append(create("p", "product-note", product.highlights.slice(0, 2).join(" · ")));
  }
  if (product.note) body.append(create("p", "product-note", product.note));
  if (source) {
    const evidence = create("div", "product-evidence");
    evidence.append(create("span", "product-compatibility", relation.label),
      create("p", "product-note", relation.condition),
      externalLink(source, "Источник вендора", "product-link"));
    body.append(evidence);
  }

  const footer = create("div", "product-footer");
  const priceText = product.price == null ? "Цена не указана" : formatPrice(product.price, product.currency);
  const price = create("p", "price", priceText);
  if (product.old_price != null) price.append(create("del", "", formatPrice(product.old_price, product.currency)));
  footer.append(price);
  const comparison = product.market_comparison;
  if (comparison?.savings > 0) {
    footer.append(create("p", "market-saving", "Дешевле на " + formatPrice(comparison.savings, comparison.currency)
      + " · " + comparison.competitor));
  }

  const actions = create("div", "product-actions");
  actions.append(detailLink("product-link", "Подробнее"));
  const ask = create("button", "product-ask", "Спросить ИИ");
  ask.type = "button";
  ask.setAttribute("aria-label", "Спросить ИИ о товаре " + name);
  ask.addEventListener("click", () => {
    if (onAsk) onAsk(product);
    else document.dispatchEvent(new CustomEvent("catalog-chat:open", { detail: { product, trigger: ask } }));
  });
  actions.append(ask);
  footer.append(actions);
  body.append(footer);
  card.append(media, body);
  return card;
}

function updateResultCount() {
  if (activeView === "offers") {
    statusLine.textContent = displayedTotal
      ? "Показано товаров со сниженной ценой: " + displayedTotal
      : "Пока нет предложений со сниженной ценой.";
  } else if (displayedDirect === 0) {
    statusLine.textContent = hasAlternatives
      ? "Показываем близкие варианты. Уточните модель или задачу, чтобы сузить выбор."
      : "Показываем товары из разных разделов. Для подбора укажите название, артикул или задачу.";
  } else if (displayedDirect < displayedTotal) {
    statusLine.textContent = "Прямых совпадений " + displayedDirect + " · Показано карточек " + displayedTotal;
  } else {
    statusLine.textContent = "Показано товаров " + displayedTotal;
  }
}

function display(data) {
  const products = data.results;
  displayedDirect = products.filter((product) => product.role === "direct").length;
  hasAlternatives = products.some((product) => product.role === "alternative");
  displayedTotal = products.length;
  currentSearchId = crypto.randomUUID?.() || Date.now() + "-" + Math.random().toString(36).slice(2);
  grid.replaceChildren(...products.map((item, index) => productCard(item, { searchId: currentSearchId, position: index + 1 })));
  cursor = data.next_offset ?? null;
  more.hidden = cursor === null;
  updateResultCount();
  if (data.snapshot) {
    const date = data.snapshot.split(" ")[0].split("-").reverse().join(".");
    snapshot.textContent = "Цены на " + date;
    snapshot.hidden = false;
  }
  document.dispatchEvent(new CustomEvent("catalog-chat:results", {
    detail: { query: data.query || "", products, snapshot: data.snapshot },
  }));
  publish("impression", {
    searchId: currentSearchId,
    directCandidates: data.direct_candidates ?? null,
    products: products.map(({ sku, role }, index) => ({ sku, role, position: index + 1 })),
  });
}

function feedEndpoint(view, query, offset = 0) {
  const endpoint = new URL(view === "offers" ? "/offers" : "/search", demoApiOrigin);
  if (view === "catalog") endpoint.searchParams.set("q", query);
  if (offset) endpoint.searchParams.set("offset", offset);
  return endpoint;
}

async function search(raw, view = "catalog") {
  const query = raw.trim();
  if (!query && view === "catalog") {
    queryField.focus();
    return;
  }

  pending?.abort();
  feedGeneration += 1;
  activeView = view;
  if (view === "catalog") activeQuery = query;
  cursor = null;
  more.hidden = true;
  moreStatus.textContent = "";
  $("catalog-all").setAttribute("aria-pressed", String(view === "catalog"));
  $("catalog-offers").setAttribute("aria-pressed", String(view === "offers"));
  $("results-title").textContent = view === "offers" ? "Товары со сниженной ценой" : "Результаты поиска";
  document.dispatchEvent(new Event("catalog:hide-suggestions"));
  const request = new AbortController();
  pending = request;
  if (view === "catalog") queryField.value = query;
  for (const button of document.querySelectorAll("[data-query]")) {
    button.classList.toggle("active", button.dataset.query === query);
  }
  const url = new URL(location.href);
  if (view === "offers") {
    url.searchParams.set("view", "offers");
  } else {
    url.searchParams.delete("view");
    url.searchParams.set("q", query);
  }
  history.replaceState(null, "", url);
  statusLine.textContent = "Ищем в каталоге…";
  delete statusLine.dataset.error;
  snapshot.hidden = true;
  grid.replaceChildren();
  document.dispatchEvent(new CustomEvent("catalog-chat:results", { detail: { query, products: [] } }));
  grid.setAttribute("aria-busy", "true");

  try {
    const endpoint = feedEndpoint(view, query);
    const response = await catalogFetch(endpoint, { signal: request.signal });
    const data = await response.json();
    if (pending !== request) return;
    if (response.status === 400) {
      statusLine.textContent = data.error || "Проверьте поисковый запрос.";
      statusLine.dataset.error = "true";
    } else if (response.ok) {
      display(data);
    } else {
      throw new Error("Сервис поиска недоступен.");
    }
  } catch (error) {
    if (pending !== request || error.name === "AbortError") return;
    statusLine.textContent = "Не удалось загрузить товары. Попробуйте ещё раз.";
    statusLine.dataset.error = "true";
  } finally {
    if (pending === request) {
      grid.setAttribute("aria-busy", "false");
      pending = null;
    }
  }
}

async function fetchMore() {
  if (paging || cursor === null || pending || $("product-dialog").open || $("catalog-chat").open) return;
  const generation = feedGeneration;
  const offset = cursor;
  paging = true;
  loadMore.disabled = true;
  moreStatus.textContent = "Загружаем товары…";
  try {
    const response = await catalogFetch(feedEndpoint(activeView, activeQuery, offset));
    if (!response.ok) throw new Error("feed");
    const data = await response.json();
    if (generation !== feedGeneration) return;
    grid.append(...data.results.map((item, index) => productCard(item, { searchId: currentSearchId, position: offset + index + 1 })));
    displayedTotal += data.results.length;
    displayedDirect += data.results.filter((item) => item.role === "direct").length;
    hasAlternatives ||= data.results.some((item) => item.role === "alternative");
    updateResultCount();
    publish("impression", {
      searchId: currentSearchId,
      directCandidates: data.direct_candidates ?? null,
      products: data.results.map(({ sku, role }, index) => ({ sku, role, position: offset + index + 1 })),
    });
    cursor = data.next_offset ?? null;
    more.hidden = cursor === null;
    moreStatus.textContent = "";
  } catch {
    if (generation === feedGeneration) moreStatus.textContent = "Товары не загрузились. Попробуйте ещё раз.";
  } finally {
    paging = false;
    loadMore.disabled = false;
  }
}

loadMore.addEventListener("click", fetchMore);
if (parentOrigin) {
  window.addEventListener("message", (event) => {
    if (event.origin === parentOrigin && event.source === window.parent
      && event.data?.source === "softline-search-host" && event.data.type === "load-more") fetchMore();
  });
}


if ("IntersectionObserver" in window) {
  let userScrolled = false;
  window.addEventListener("scroll", () => {
    userScrolled = true;
    if (more.getBoundingClientRect().top < window.innerHeight + 160) fetchMore();
  }, { passive: true });
  const observer = new IntersectionObserver((entries) => {
    if (userScrolled && entries.some(({ isIntersecting }) => isIntersecting)) fetchMore();
  }, { rootMargin: "160px" });
  observer.observe(more);
}
$("catalog-all").addEventListener("click", () => {
  if (activeView !== "catalog") search(queryField.value || activeQuery || "сервер");
});
$("catalog-offers").addEventListener("click", () => {
  if (activeView !== "offers") search("", "offers");
});

form.addEventListener("submit", (event) => {
  event.preventDefault();
  search(queryField.value);
});

for (const example of document.querySelectorAll("[data-query]")) {
  example.addEventListener("click", () => search(example.dataset.query));
}

$("integration-open").addEventListener("click", () => {
  $("embed-code").value = '<div id="softline-search"></div>\n<script defer src="' + new URL('.', location.href).href
    + 'embed.js" data-target="#softline-search"></script>';
  $("copy-status").textContent = "";
  dialog.showModal();
});
$("integration-close").addEventListener("click", () => dialog.close());
$("copy-code").addEventListener("click", async () => {
  const snippet = $("embed-code");
  try {
    await navigator.clipboard.writeText(snippet.value);
    $("copy-status").textContent = "Код скопирован.";
  } catch {
    snippet.select();
    $("copy-status").textContent = "Выделили код. Скопируйте его сочетанием клавиш.";
  }
});

const initial = params.get("q")?.slice(0, 220).trim();
if (params.get("view") === "offers") {
  search(initial || "", "offers");
} else if (initial || !embedded) {
  search(initial || "сервер 2U до 2 млн");
} else {
  statusLine.textContent = "Введите запрос, чтобы увидеть товары.";
}
