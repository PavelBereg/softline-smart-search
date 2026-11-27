"""Сопоставление цены с проверенными предложениями внешнего поставщика."""

import json
import os
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from .query import compact

MAX_AGE = timedelta(hours=48)
MAX_SNAPSHOT_GAP = timedelta(hours=24)
PRICE_BASIS = "with_vat_without_delivery"


def parse_price(value):
    amount = Decimal(str(value)) * 100
    if not amount.is_finite() or amount <= 0 or amount != amount.to_integral_value():
        raise ValueError("Некорректная цена")
    return int(amount)


def currency(value):
    return "RUB" if value in {"RUB", "RUR"} else value


class PriceWatch:
    def __init__(self, snapshot, path=None):
        path = path or os.getenv("SOFTLINE_COMPETITOR_FEED")
        self.quotes = {}
        if not path:
            return
        stamp = datetime.fromisoformat(snapshot)
        self.snapshot = stamp if stamp.tzinfo else stamp.replace(tzinfo=ZoneInfo("Europe/Moscow"))
        with Path(path).open(encoding="utf-8") as stream:
            records = json.load(stream)
        if not isinstance(records, list):
            raise ValueError("Выгрузка цен конкурентов должна содержать массив предложений.")
        for entry in records:
            quote = self.valid_quote(entry)
            if quote:
                self.quotes.setdefault(quote["sku"], []).append(quote)

    @staticmethod
    def valid_quote(entry):
        try:
            if not isinstance(entry, dict) or entry.get("terms_verified") is not True or entry.get("basis") != PRICE_BASIS:
                return None
            fields = ("sku", "vendor_code", "currency", "competitor", "source", "observed_at")
            if any(not isinstance(entry.get(key), str) or not entry[key].strip() for key in fields):
                return None
            url = urlsplit(entry["source"])
            if (url.scheme != "https" or not url.hostname or "." not in url.hostname or
                    url.hostname == "store.softline.ru" or url.username or url.password):
                return None
            stamp = datetime.fromisoformat(entry["observed_at"].replace("Z", "+00:00"))
            if stamp.tzinfo is None:
                return None
            return {
                "sku": entry["sku"], "vendor_code": compact(entry["vendor_code"]),
                "currency": currency(entry["currency"]), "competitor": entry["competitor"][:100],
                "source": entry["source"], "observed_at": stamp,
                "softline_price": parse_price(entry["softline_price"]),
                "other_price": parse_price(entry["competitor_price"]),
            }
        except (ValueError, KeyError, InvalidOperation, TypeError):
            return None

    def match(self, offer, now=None):
        known = self.quotes.get(offer["id"])
        if not known or not offer["price"] or not offer["code"]:
            return None
        now = now or datetime.now(timezone.utc)
        if not timedelta(0) <= now - self.snapshot <= MAX_AGE:
            return None
        chosen = [
            quote for quote in known
            if timedelta(0) <= now - quote["observed_at"] <= MAX_AGE
            and abs(quote["observed_at"] - self.snapshot) <= MAX_SNAPSHOT_GAP
            and quote["vendor_code"] == offer["code"]
            and quote["currency"] == currency(offer["currency"])
            and quote["softline_price"] == offer["price"]
        ]
        best = min(chosen, key=lambda quote: quote["other_price"], default=None)
        if not best:
            return None
        return {
            "competitor": best["competitor"], "source": best["source"],
            "observed_at": best["observed_at"].isoformat(), "currency": best["currency"],
            "other_price": best["other_price"] / 100,
            "savings": (best["other_price"] - offer["price"]) / 100,
        }
