(() => {
  "use strict";
  const get = (id) => document.getElementById(id);
  const panel = get("catalog-chat");
  const launch = get("chat-open");
  const form = get("chat-form");
  const input = get("chat-message");
  const sendButton = get("chat-send");
  const log = get("chat-log");
  const scrollArea = get("chat-scroll");
  const progress = get("chat-progress");
  const starters = get("chat-starters");
  let selected = null;
  let visible = [];
  let query = "";
  let history = [];
  let pending = null;
  let trigger = launch;
  const beaver = createBeaver(panel, input, (message) => {
    progress.hidden = false;
    progress.classList.add("error");
    progress.textContent = message;
    scrollToEnd();
  }, () => openChat());

  function scrollToEnd() {
    scrollArea.scrollTop = scrollArea.scrollHeight;
  }

  function setProduct(product) {
    selected = product;
    get("chat-context").hidden = !product;
    get("chat-context-label").textContent = product ? productName(product) : "";
    renderQuestions();
  }

  function renderQuestions() {
    const questions = selected ? [
      ["product_price", "Сколько стоит?"],
      ["product_related", "Есть похожие товары?"],
    ] : [
      ["find_products", query ? "Что подходит под мой запрос?" : "Подбери сервер"],
      ...(visible.length >= 2 ? [["compare_results", "Сравни первые два товара"]] : []),
      ["show_offers", "Есть товары со скидкой?"],
    ];
    starters.replaceChildren(...questions.map(([action, question]) => {
      const button = create("button", "", question);
      button.type = "button";
      button.disabled = pending !== null;
      button.addEventListener("click", () => send(question, action));
      return button;
    }));
  }

  function openChat(product = null, source = launch) {
    setProduct(product);
    if (!panel.open) {
      trigger = source;
      document.body.classList.add("chat-open");
      launch.setAttribute("aria-expanded", "true");
      panel.show();
      beaver.open();
    }
    panel.scrollIntoView({ block: "nearest" });
    (product ? get("chat-close") : input).focus({ preventScroll: true });
    scrollToEnd();
  }

  function snapshotLabel(date) {
    if (!date) return;
    const day = date.split(" ")[0].split("-").reverse().join(".");
    get("chat-footnote").textContent = "Цены на " + day + ". Наличие уточняйте в магазине.";
  }

  function createMessage(text, role) {
    const message = document.createElement("p");
    message.className = "chat-message " + role;
    message.textContent = text;
    return message;
  }

  function appendAnswer(data) {
    const entry = document.createElement("div");
    entry.className = "chat-entry";
    entry.append(createMessage(data.answer, "assistant"));
    const model = data.model?.replace(/^qwen3\.5:/i, "Qwen3.5-").replace(/(\d)b$/, "$1B");
    const source = data.answer_from === "fallback" ? "Резервный ответ"
      : model && data.answer_from === "model" ? "Ответ ИИ · " + model
      : model ? "Подбор ИИ · " + model + " · данные каталога"
      : "Ответ из каталога";
    entry.append(create("p", "chat-answer-source", source));

    const links = document.createElement("ul");
    links.className = "chat-products";
    for (const product of data.products) {
      const url = verifiedUrl(product.url, "store.softline.ru");
      if (!url) continue;
      const item = document.createElement("li");
      const link = document.createElement("a");
      link.href = url;
      link.target = "_blank";
      link.rel = "noopener";
      link.textContent = productName(product);
      const tag = product.sku === data.recommended_sku ? "Рекомендация"
        : { alternative: "Альтернатива", browse: "Из каталога" }[product.role];
      const metadata = [tag, product.price == null ? null : formatPrice(product.price, product.currency)].filter(Boolean);
      if (metadata.length) {
        const label = document.createElement("small");
        label.textContent = metadata.join(" · ");
        link.append(label);
      }
      if (product.note) link.append(create("small", "", product.note));
      item.append(link);
      const evidence = verifiedUrl(product.relation?.source, "astra.ru");
      if (evidence) {
        const citation = document.createElement("a");
        citation.href = evidence;
        citation.target = "_blank";
        citation.rel = "noopener";
        citation.textContent = product.relation.condition + " · Источник";
        citation.className = "chat-evidence";
        item.append(citation);
      }
      const market = publicPriceSource(product.market_comparison?.source);
      if (market) {
        const citation = document.createElement("a");
        citation.href = market;
        citation.target = "_blank";
        citation.rel = "noopener";
        citation.textContent = "Источник цены · " + product.market_comparison.competitor;
        citation.className = "chat-evidence";
        item.append(citation);
      }
      links.append(item);
    }
    if (links.children.length) entry.append(links);
    log.append(entry);
    snapshotLabel(data.snapshot);
    beaver.answer(data.answer, data.conversation_action === "close", () => panel.close());
  }

  async function send(raw, action, replace = false) {
    const message = raw.trim();
    if (!message || (pending && !replace)) return;
    if (pending) {
      pending.controller.abort();
      pending.bubble.remove();
    }

    const controller = new AbortController();
    const bubble = createMessage(message, "user");
    const request = { controller, bubble };
    pending = request;
    if (!action) input.value = "";
    sendButton.disabled = true;
    renderQuestions();
    progress.hidden = false;
    progress.classList.remove("error");
    progress.textContent = action ? "Смотрю товары…" : "Секунду…";
    log.append(bubble);
    scrollToEnd();

    try {
      const response = await catalogFetch("/chat", {
        method: "POST",
        signal: controller.signal,
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message, action, context: { query, visible, selected: selected?.sku }, history }),
      });
      if (response.status === 429) throw new Error("Слишком много вопросов подряд. Попробуйте через несколько секунд.");
      const data = await response.json();
      if (pending !== request) return;
      if (response.status === 400 || response.status === 413) {
        throw new Error(data.error || "Проверьте вопрос.");
      }
      if (!response.ok) throw new Error("Не удалось получить ответ. Попробуйте ещё раз.");
      history = [...history, {
        question: message, answer: data.answer.length > 300
          ? data.answer.slice(0, 130) + " … " + data.answer.slice(-167) : data.answer,
        skus: data.products.map(({ sku }) => sku), query: data.query,
        recommended_sku: data.recommended_sku,
      }].slice(-6);
      appendAnswer(data);
      progress.hidden = true;
    } catch (error) {
      if (pending !== request) return;
      bubble.remove();
      progress.classList.add("error");
      progress.textContent = error instanceof TypeError ? "Сервис чата недоступен. Попробуйте ещё раз." : error.message;
      if (!action && !input.value) input.value = message;
    } finally {
      if (pending === request) {
        pending = null;
        sendButton.disabled = false;
        renderQuestions();
        if (panel.open && document.activeElement !== input && !panel.contains(document.activeElement)) {
          (action ? get("chat-close") : input).focus({ preventScroll: true });
        }
        scrollToEnd();
      }
    }
  }

  launch.addEventListener("click", () => openChat());
  get("chat-close").addEventListener("click", () => beaver.close(() => panel.close()));
  get("chat-clear-product").addEventListener("click", () => {
    setProduct(null);
    input.focus({ preventScroll: true });
  });
  panel.addEventListener("close", () => {
    document.body.classList.remove("chat-open");
    launch.setAttribute("aria-expanded", "false");
    (trigger.isConnected ? trigger : launch).focus({ preventScroll: true });
  });
  panel.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      event.preventDefault();
      panel.close();
    }
  });
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    send(input.value);
  });
  input.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      send(input.value);
    }
  });
  renderQuestions();
  document.addEventListener("catalog-chat:open", (event) => {
    const { product, trigger: source } = event.detail;
    openChat(product, source);
    if (product) send("Расскажите об этом товаре", "product_overview", true);
  });
  document.addEventListener("catalog-chat:results", (event) => {
    query = event.detail.query || "";
    visible = event.detail.products.map((product) => product.sku);
    renderQuestions();
    snapshotLabel(event.detail.snapshot);
  });
})();
