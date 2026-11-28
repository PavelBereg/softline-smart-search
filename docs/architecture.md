# Архитектура умного поиска Softline

[Рабочий стенд](https://pavelbereg.github.io/softline-smart-search/stand/) · [Демо на данных задачи](https://pavelbereg.github.io/softline-smart-search/demo.mp4?take=3) · [Запуск и интеграция](../README.md#витрина-и-интеграция)

## Подготовка каталога

Индекс собирается командами CLI. При смене снимка заново создаются векторы и темы, поскольку они привязаны к контрольной сумме SQLite. Поисковый процесс открывает SQLite для чтения. Снимок от 25 ноября 2026 года задаёт цены и доступность, которые видит покупатель.

```mermaid
flowchart LR
    feed["XML Softline · предложения и категории"]
    modelFile["Веса multilingual-e5-small в ONNX"]
    catalog[("index · SQLite, карточки и FTS5")]
    vectors[("embed · catalog.npz с векторами")]
    topics[("cluster · catalog.topics.npz с темами")]

    feed --> catalog -->|"Доступные карточки"| vectors --> topics
    modelFile --> vectors

    classDef store fill:#E8F6EF,stroke:#437A61,color:#183D2E
    classDef process fill:#F1E9FB,stroke:#8055AD,color:#302044
    class catalog,vectors,topics store
    class modelFile process
```

При индексации SKU группируются в карточки. Текст карточки для E5 включает название, производителя, категорию и атрибуты. Модель запускается через ONNX Runtime CPU с префиксом `passage:` для карточек и `query:` для запросов. NumPy сравнивает нормированные векторы, а сферическая кластеризация делит каталог на группы, до 32 тем. Правила совместимости составлены по реестру вендора и хранят версию и ссылку на источник. Внешние цены принимаются из отдельной проверенной выгрузки, если она доступна. [Сборка SQLite](../smart_search/catalog.py) · [E5, индекс и темы](../smart_search/models.py) · [Правила совместимости](../smart_search/relations.py) · [Проверка внешних цен](../smart_search/market.py)

## Поиск и ранжирование

```mermaid
flowchart TB
    request["GET /search · запрос и offset"]
    interpret["Нормализация и извлечение ограничений"]
    exactSku["Точное совпадение по SKU или артикулу"]
    bm25["FTS5 / BM25 · до 50 кандидатов"]
    semantic["E5 / NumPy · до 50 кандидатов"]
    fusion["RRF · объединение и приоритет совпадений в названии"]
    rerank["mMARCO MiniLM · до 20 кандидатов"]
    verify["Проверка прямых совпадений и подбор предложения"]
    output["До четырёх карточек, роли и next_offset"]

    request --> interpret
    request --> exactSku
    interpret --> bm25 --> fusion
    interpret --> semantic --> fusion
    fusion -->|"Режим hybrid"| verify
    fusion -.->|"Режим rerank"| rerank --> verify
    exactSku --> verify
    verify --> output

    classDef retrieval fill:#F1E9FB,stroke:#8055AD,color:#302044
    classDef result fill:#EAF2FF,stroke:#4066A1,color:#152E53
    class bm25,semantic,fusion,rerank retrieval
    class request,output result
```

Нормализация учитывает раскладку, опечатки и словарь сленга. Для обычной выдачи сервис проверяет тип, категорию, вендора, бюджет и высоту по конкретным предложениям. Точное совпадение по SKU или артикулу поднимается первым. Поисковая страница упорядочена от прямых совпадений к альтернативам и товарам для просмотра. Интерфейс подписывает альтернативы, а при слабом совпадении предлагает уточнить запрос. Стенд работает в режиме `hybrid`. В режиме `bm25` остаётся текстовый поиск. [Обработка запроса](../smart_search/query.py) · [Ранжирование и выдача](../smart_search/engine.py)

| Маршрут | Что делает сервер |
| --- | --- |
| `GET /suggest?q=…` | Подбирает до четырёх карточек через префиксный FTS5. |
| `GET /product?sku=…` | Загружает карточку, опубликованные связи вендоров и похожие товары. Для похожих товаров учитываются E5, раздел и тема. |
| `GET /offers?offset=…` | Группирует предложения со снижением цены и показывает цену из снимка рядом с предыдущей. |
| `GET /health` | Возвращает режим поиска и дату каталога. Готовность Ollama проверяется отдельным запросом в чат. |

## БобрБот и RAG

Браузер передаёт в `POST /chat` вопрос, видимые и выбранные SKU и до шести последних пар «вопрос — ответ». Для свободного запроса Qwen определяет намерение. Ниже показан сценарий, в котором модель подбирает товар и предлагает один вариант на основе извлечённых карточек.

```mermaid
sequenceDiagram
    participant Ui as БобрБот в браузере
    participant Python as Python API и агент
    participant Ollama as Ollama с Qwen3.5‑4B
    participant Store as Поиск и SQLite

    Ui->>Python: POST /chat с вопросом, историей и SKU
    Python->>Ollama: Определить намерение
    Ollama-->>Python: Намерение «подбор»
    Python->>Ollama: Контекст и доступные инструменты
    Ollama-->>Python: search_catalog с запросом
    Python->>Python: Проверить аргументы и сохранить ограничения
    Python->>Store: Подобрать кандидатов по каталогу
    Store-->>Python: SKU, цены, характеристики и роли
    Python->>Ollama: Передать прямые совпадения и номера фактов
    Ollama-->>Python: Номер товара и номера фактов
    Python->>Python: Проверить номера и подставить значения
    Python-->>Ui: Ответ, карточки, источники и recommended_sku
```

Готовые кнопки используют операции каталога напрямую. При уточнении об уже рекомендованном товаре агент читает карточку по `recommended_sku`. В товарных ответах цена и проверяемые характеристики берутся из каталога. В ответе возвращаются фактически использованная модель, инструменты и `answer_from`. При сбое модели поиск, карточки и готовые вопросы остаются доступны. [Агент и формирование ответа](../smart_search/assistant.py) · [Список инструментов и проверка аргументов](../smart_search/agent_tools.py) · [Контракт HTTP API](../smart_search/api.py)

## Размещение

### Публичный стенд сейчас

```mermaid
flowchart TB
    browser["Браузер жюри"]
    pages["GitHub Pages · файлы витрины"]
    tunnel["Публичный HTTPS-туннель"]
    subgraph mac[" "]
        demoProxy["Nginx на Mac · ограничение частоты"]
        demoApi["Python API · поиск и агент"]
        demoOllama["Ollama · Qwen3.5‑4B"]
        demoData[("Каталог, E5 и темы")]
    end

    browser -->|"HTML, CSS, JavaScript и медиа"| pages
    browser -->|"Поиск, карточка и чат"| tunnel --> demoProxy --> demoApi
    demoApi --> demoData
    demoApi <-->|"Вызовы модели"| demoOllama

    classDef edge fill:#EAF2FF,stroke:#4066A1,color:#152E53
    classDef compute fill:#F1E9FB,stroke:#8055AD,color:#302044
    classDef disk fill:#E8F6EF,stroke:#437A61,color:#183D2E
    class browser,pages,tunnel edge
    class demoProxy,demoApi,demoOllama compute
    class demoData disk
    style mac fill:#FAF8FD,stroke:#CDBBDC,color:#302044
```

Публичная витрина и видео открываются по HTTPS. Доступность поиска и чата зависит от Mac и туннеля. В выбранном проекте Cloud.ru на этапе настройки не хватало квот CPU, RAM и диска для ВМ.

По памятке организаторов стенд должен быть доступен с момента сдачи до **23:59 МСК 3 декабря 2026 года**, включая живой питч. До 15 декабря стенд потребуется восстановить в течение 24 часов, если организатор запросит повторный показ. Публичного адреса достаточно для доступа только пока работают сервис и модель. [Регламент, пп. 4.5, 4.7, 5.2 и 5.3.1](https://xn--80ancabkw0c4a.xn--p1ai/regulations/v1.html)

### Перенос на отдельную ВМ

```mermaid
flowchart TB
    browser["Браузер жюри или витрина магазина"]
    ingress["Публичный домен · завершение TLS"]
    subgraph vm[" "]
        web["Docker Compose · Nginx"]
        app["app · витрина, Python API, поиск и агент"]
        ollama["ollama · внутренний API модели"]
        data[("data/ · индекс и ONNX-модели")]
        weights[("ollama_models · том весов Qwen")]
    end

    browser -->|"HTTPS"| ingress -->|"HTTP к прокси"| web --> app
    app <-->|"Внутренняя сеть Compose"| ollama
    app --> data
    ollama --> weights

    classDef edge fill:#EAF2FF,stroke:#4066A1,color:#152E53
    classDef compute fill:#F1E9FB,stroke:#8055AD,color:#302044
    classDef disk fill:#E8F6EF,stroke:#437A61,color:#183D2E
    class browser,ingress edge
    class web,app,ollama compute
    class data,weights disk
    style vm fill:#FAF8FD,stroke:#CDBBDC,color:#302044
```

Конфигурация Compose включает Nginx, Python и Ollama. Индекс и ONNX-модели подключаются через каталог `data/`, веса Qwen сохраняются в томе `ollama_models`. HTTPS для публичного домена настраивается перед Nginx. После запуска с другой сети проверьте, что витрина открывается, выдача возвращает четыре прямых совпадения для серверов 2U до 2 млн ₽, а свободный запрос в чат возвращает `model: qwen3.5:4b`. [Compose](../deploy/compose.yaml) · [Инструкция запуска](../README.md#развёртывание-проверочного-стенда-на-вм)
