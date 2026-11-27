(() => {
  "use strict";
  const list = $("suggestions");
  const dialog = $("product-dialog");
  const content = $("product-detail");
  let timer, request, details, trigger;
  let options = [];
  let active = -1;

  function hideSuggestions() {
    clearTimeout(timer);
    request?.abort();
    list.hidden = true;
    list.replaceChildren();
    options = [];
    active = -1;
    queryField.setAttribute("aria-expanded", "false");
    queryField.removeAttribute("aria-activedescendant");
  }

  function selectSuggestion(item) {
    hideSuggestions();
    showProduct(item.sku, queryField);
  }

  function showSuggestions(items) {
    options = items;
    active = -1;
    list.replaceChildren(...items.map((item, index) => {
      const row = create("div", "suggestion");
      row.id = "suggestion-" + index;
      row.setAttribute("role", "option");
      row.setAttribute("aria-selected", "false");
      row.append(create("span", "suggestion-name", productName(item)), create("small", "",
        item.price == null ? item.vendor : formatPrice(item.price, item.currency)));
      row.addEventListener("pointerdown", (event) => event.preventDefault());
      row.addEventListener("click", () => selectSuggestion(item));
      return row;
    }));
    list.hidden = !items.length;
    queryField.setAttribute("aria-expanded", String(Boolean(items.length)));
  }

  queryField.addEventListener("input", () => {
    hideSuggestions();
    const typed = queryField.value.trim();
    if (typed.length < 2) return;
    timer = setTimeout(async () => {
      const pendingSuggestion = new AbortController();
      request = pendingSuggestion;
      try {
        const url = new URL("/suggest", location.origin);
        url.searchParams.set("q", typed);
        const response = await fetch(url, { signal: pendingSuggestion.signal });
        if (!response.ok) return;
        const data = await response.json();
        if (document.activeElement === queryField && queryField.value.trim() === typed
          && !pendingSuggestion.signal.aborted) showSuggestions(data.results);
      } catch {
        // Обычный поиск доступен независимо от подсказок.
      }
    }, 180);
  });
  queryField.addEventListener("blur", hideSuggestions);
  queryField.addEventListener("keydown", (event) => {
    if (list.hidden) return;
    if (event.key === "Escape") {
      event.preventDefault();
      hideSuggestions();
    } else if (["ArrowDown", "ArrowUp"].includes(event.key)) {
      event.preventDefault();
      const step = event.key === "ArrowDown" ? 1 : -1;
      active = (active < 0 && step < 0) ? options.length - 1 : (active + step + options.length) % options.length;
      [...list.children].forEach((row, i) => row.setAttribute("aria-selected", String(i === active)));
      queryField.setAttribute("aria-activedescendant", list.children[active].id);
    } else if (event.key === "Enter" && active >= 0) {
      event.preventDefault();
      selectSuggestion(options[active]);
    }
  });
  document.addEventListener("catalog:hide-suggestions", hideSuggestions);

  function externalLink(url, label, className) {
    const link = create("a", className, label);
    link.href = url;
    link.target = "_blank";
    link.rel = "noopener";
    return link;
  }

  function graph(data) {
    const section = create("section", "related");
    section.append(create("h3", "", "Связанные решения"));
    if (!data.relations.length) {
      section.append(create("p", "", "В этом снимке похожих решений не найдено."));
      return section;
    }
    const branches = create("ul", "graph-branches");
    for (const edge of data.relations) {
      const branch = create("li", "graph-branch");
      branch.dataset.type = edge.type;
      branch.append(create("span", "edge-label", edge.label));
      const name = create("button", "graph-product", productName(edge.product));
      name.type = "button";
      name.addEventListener("click", () => showProduct(edge.product.sku));
      branch.append(name);
      if (edge.product.price != null) {
        branch.append(create("strong", "graph-price", formatPrice(edge.product.price, edge.product.currency)));
      }
      branch.append(create("p", "", edge.condition));
      const source = verifiedUrl(edge.source, "astra.ru");
      if (source) branch.append(externalLink(source, "Источник вендора", "product-link"));
      branches.append(branch);
    }
    section.append(create("div", "graph-root", productName(data.product)), branches);
    if (data.relations.some((edge) => edge.type === "vendor_scope")) {
      section.append(create("p", "graph-footnote", "Перед покупкой сверьте версии лицензий с документом производителя."));
    }
    return section;
  }

  function drawProduct(data) {
    const product = data.product;
    $("product-title").textContent = productName(product);
    const summary = create("div", "detail-summary");
    const pictureBox = create("div", "detail-picture", product.vendor);
    const image = verifiedUrl(product.image_url, "img.softline.com");
    if (image) {
      const picture = create("img");
      picture.alt = "";
      picture.addEventListener("load", () => pictureBox.replaceChildren(picture), { once: true });
      picture.src = image;
    }
    const facts = create("div", "detail-facts");
    facts.append(create("p", "detail-meta", product.display_category || product.vendor));
    const prices = create("p", "detail-price", product.price == null ? "Цена не указана" : formatPrice(product.price, product.currency));
    if (product.old_price != null) prices.append(create("del", "", formatPrice(product.old_price, product.currency)));
    facts.append(prices);
    if (data.snapshot) {
      const day = data.snapshot.split(" ")[0].split("-").reverse().join(".");
      facts.append(create("p", "detail-meta", "Цена на " + day));
    }
    const quote = product.market_comparison;
    const priceSource = publicPriceSource(quote?.source);
    if (quote && priceSource) {
      const compare = create("div", "market-detail");
      const date = new Date(quote.observed_at).toLocaleDateString("ru-RU", { timeZone: "Europe/Moscow" });
      compare.append(
        create("p", "", quote.competitor + " · " + formatPrice(quote.other_price, quote.currency) + " · " + date),
        externalLink(priceSource, "Источник цены", "product-link"),
      );
      facts.append(compare);
    }
    if (product.highlights?.length) {
      const highlights = create("ul", "detail-highlights");
      highlights.append(...product.highlights.map((value) => create("li", "", value)));
      facts.append(highlights);
    }
    if (product.description || product.vendor_code) {
      const specs = create("details", "detail-specs");
      specs.append(create("summary", "", "Все характеристики"));
      if (product.vendor_code) specs.append(create("p", "", "Артикул " + product.vendor_code));
      if (product.description) specs.append(create("p", "", product.description));
      facts.append(specs);
    }
    const actions = create("div", "detail-actions");
    const url = verifiedUrl(product.url, "store.softline.ru");
    if (url) actions.append(externalLink(url, "В магазин", "primary-button"));
    const ask = create("button", "integration-button", "Спросить ИИ");
    ask.type = "button";
    ask.addEventListener("click", () => {
      dialog.close();
      document.dispatchEvent(new CustomEvent("catalog-chat:open", {
        detail: { product, trigger: $("chat-open") },
      }));
    });
    actions.append(ask);
    facts.append(actions);
    summary.append(pictureBox, facts);
    content.replaceChildren(summary, graph(data));
  }

  async function showProduct(sku, source) {
    details?.abort();
    const next = new AbortController();
    details = next;
    if (!dialog.open) {
      trigger = source;
      document.body.classList.add("product-open");
      dialog.showModal();
    }
    $("product-title").textContent = "Карточка товара";
    content.replaceChildren(create("p", "", "Загружаем карточку…"));
    dialog.scrollTop = 0;
    try {
      const url = new URL("/product", location.origin);
      url.searchParams.set("sku", sku);
      const response = await fetch(url, { signal: next.signal });
      if (!response.ok) throw new Error("product");
      const data = await response.json();
      if (next.signal.aborted) return;
      drawProduct(data);
      const page = new URL(location.href);
      page.searchParams.set("product", sku);
      history.replaceState(null, "", page);
    } catch (error) {
      if (error.name !== "AbortError") content.replaceChildren(create("p", "", "Карточка не загрузилась. Попробуйте ещё раз."));
    }
  }

  document.addEventListener("catalog-detail", (event) => showProduct(event.detail.sku, event.detail.trigger));
  $("product-close").addEventListener("click", () => dialog.close());
  dialog.addEventListener("close", () => {
    details?.abort();
    document.body.classList.remove("product-open");
    const page = new URL(location.href);
    page.searchParams.delete("product");
    history.replaceState(null, "", page);
    if (!$("catalog-chat").open) trigger?.focus();
    trigger = null;
  });
  const initial = new URLSearchParams(location.search).get("product");
  if (initial) showProduct(initial);
})();
