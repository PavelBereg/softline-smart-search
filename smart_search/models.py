"""Локальный ONNX-инференс и индекс нормированных эмбеддингов."""

import hashlib
import json
import os
import platform
import shutil
import sqlite3
import time
import urllib.error
import urllib.request
from pathlib import Path
from tempfile import NamedTemporaryFile

from .catalog import MODELS

E5 = ("intfloat/multilingual-e5-small", "614241f622f53c4eeff9890bdc4f31cfecc418b3")
RERANKER = ("cross-encoder/mmarco-mMiniLMv2-L12-H384-v1", "1427fd652930e4ba29e8149678df786c240d8825")
PASSAGE_LENGTH = 96
LAYOUT = {"embedder": E5, "length": PASSAGE_LENGTH}


def download_file(repo, revision, name, target):
    if target.is_file():
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    url = f"https://huggingface.co/{repo}/resolve/{revision}/{name}?download=true"
    request = urllib.request.Request(url, headers={"User-Agent": "SoftlineSearchPrototype/0.1"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(request, timeout=45) as source:
                with NamedTemporaryFile(dir=target.parent) as temp:
                    shutil.copyfileobj(source, temp)
                    temp.flush()
                    expected_size = source.headers.get("Content-Length")
                    if expected_size and temp.tell() != int(expected_size):
                        raise OSError(f"Неполная загрузка {name}")
                    os.link(temp.name, target)
            return
        except FileExistsError:
            return
        except (OSError, urllib.error.URLError):
            if attempt == 2:
                raise
            time.sleep(2**attempt)


def download_model(which, models=MODELS):
    repo, revision = E5 if which == "e5" else RERANKER
    arm = platform.machine().lower() in {"arm64", "aarch64"}
    weight = (
        "model_qint8_avx512_vnni.onnx" if which == "e5"
        else "model_qint8_arm64.onnx" if arm else "model_quint8_avx2.onnx"
    )
    target = models / which
    download_file(repo, revision, "tokenizer.json", target / "tokenizer.json")
    download_file(repo, revision, "onnx/" + weight, target / "model.onnx")


class OnnxModel:
    def __init__(self, directory: Path, length: int):
        import onnxruntime as ort
        from tokenizers import Tokenizer

        options = ort.SessionOptions()
        options.intra_op_num_threads = min(6, os.cpu_count() or 1)
        options.inter_op_num_threads = 1
        self.session = ort.InferenceSession(
            str(directory / "model.onnx"), sess_options=options,
            providers=["CPUExecutionProvider"],
        )
        self.names = {value.name for value in self.session.get_inputs()}
        self.tokenizer = Tokenizer.from_file(str(directory / "tokenizer.json"))
        self.tokenizer.enable_padding(pad_id=1, pad_token="<pad>")
        self.tokenizer.enable_truncation(max_length=length)

    def infer(self, texts):
        import numpy as np

        tokens = self.tokenizer.encode_batch(texts)
        feeds = {
            name: np.array([getattr(t, field) for t in tokens], dtype=np.int64)
            for name, field in (
                ("input_ids", "ids"), ("attention_mask", "attention_mask"),
                ("token_type_ids", "type_ids"),
            )
            if name in self.names
        }
        return self.session.run(None, feeds)[0], feeds["attention_mask"]

    def encode(self, texts):
        import numpy as np

        hidden_state, attention = self.infer(texts)
        mask = attention[:, :, None].astype(np.float32)
        average = (hidden_state * mask).sum(axis=1) / mask.sum(axis=1)
        return average / np.maximum(np.linalg.norm(average, axis=1, keepdims=True), 1e-12)

    def score(self, query, texts):
        logits, _ = self.infer([(query, text) for text in texts])
        return logits.reshape(-1)


def passage(card):
    return ". ".join(card[name] for name in ("title", "vendor", "category", "attributes") if card[name])


def vector_path(database):
    return database.with_suffix(".npz")


def signature(database):
    with database.open("rb") as source:
        catalog_hash = hashlib.file_digest(source, "sha256").hexdigest()
    return json.dumps([catalog_hash, LAYOUT], sort_keys=True)


def build_vectors(database, models=MODELS, batch_size=48):
    import numpy as np

    fingerprint = signature(database)
    db = sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    try:
        cards = db.execute("SELECT * FROM cards WHERE available ORDER BY id").fetchall()
    finally:
        db.close()
    model = OnnxModel(models / "e5", PASSAGE_LENGTH)
    parts = []
    for start in range(0, len(cards), batch_size):
        texts = ["passage: " + passage(row) for row in cards[start:start + batch_size]]
        parts.append(model.encode(texts))
        if start % (batch_size * 20) == 0:
            print(f"Эмбеддинги {min(start + batch_size, len(cards))}/{len(cards)}", flush=True)
    if signature(database) != fingerprint:
        raise ValueError("Индекс каталога сменился во время расчёта эмбеддингов.")
    output = vector_path(database)
    with NamedTemporaryFile(dir=output.parent, delete=False) as stream:
        temp = Path(stream.name)
        try:
            np.savez(stream, ids=np.array([row["id"] for row in cards]),
                     vectors=np.vstack(parts), signature=fingerprint)
            stream.close()
            temp.replace(output)
        finally:
            temp.unlink(missing_ok=True)
    return len(cards)


def topic_path(database):
    return database.with_suffix(".topics.npz")


def build_topics(database, count=32):
    """Сферическая кластеризация уже нормированных карточек."""
    import numpy as np

    fingerprint = signature(database)
    with np.load(vector_path(database)) as index:
        if index["signature"].item() != fingerprint:
            raise ValueError("Сначала пересчитайте эмбеддинги каталога.")
        vectors = index["vectors"].astype(np.float32)
        ids = index["ids"]
    count = min(count, len(ids))
    rng = np.random.default_rng(42)
    centers = vectors[rng.choice(len(ids), count, replace=False)].copy()
    for _ in range(12):
        labels = (vectors @ centers.T).argmax(axis=1)
        totals = np.zeros_like(centers)
        np.add.at(totals, labels, vectors)
        norms = np.linalg.norm(totals, axis=1)
        existing = norms > 0
        centers[existing] = totals[existing] / norms[existing, None]
    labels = (vectors @ centers.T).argmax(axis=1)
    if signature(database) != fingerprint:
        raise ValueError("Каталог изменился во время расчёта тем.")
    output = topic_path(database)
    with NamedTemporaryFile(dir=output.parent, delete=False) as stream:
        temp = Path(stream.name)
        try:
            np.savez(stream, ids=ids, labels=labels, signature=fingerprint)
            stream.close()
            temp.replace(output)
        finally:
            temp.unlink(missing_ok=True)
    return len(set(labels))


class VectorIndex:
    def __init__(self, database, models=MODELS):
        import numpy as np

        fingerprint = signature(database)
        with np.load(vector_path(database)) as data:
            if data["signature"].item() != fingerprint:
                raise ValueError("Эмбеддинги относятся к другой сборке каталога. Выполните embed.")
            self.ids = data["ids"]
            self.vectors = data["vectors"].astype(np.float32)
        self.model = OnnxModel(models / "e5", PASSAGE_LENGTH)
        self.topics = {}
        if topic_path(database).is_file():
            with np.load(topic_path(database)) as data:
                if data["signature"].item() == fingerprint:
                    self.topics = dict(zip(data["ids"].tolist(), data["labels"].tolist()))

    def retrieve(self, text, eligible, limit):
        if not text:
            return {}
        vector = self.model.encode(["query: " + text])[0]
        return self.rank_vectors(vector, eligible, limit)

    def neighbors(self, card_id, text, eligible, limit):
        import numpy as np

        source = np.flatnonzero(self.ids == card_id)
        if not len(source):
            return self.retrieve(text, eligible, limit)
        return self.rank_vectors(self.vectors[source[0]], eligible, limit)

    def rank_vectors(self, vector, eligible, limit):
        import numpy as np

        if eligible is None:
            positions = np.arange(len(self.ids))
        else:
            positions = np.flatnonzero(np.isin(self.ids, list(eligible)))
        if not len(positions):
            return {}
        scores = self.vectors[positions] @ vector
        best = np.argsort(-scores, kind="stable")[:limit]
        return {int(self.ids[positions[i]]): float(scores[i]) for i in best}
