"""Названия и характеристики для покупателя, основанные на полях каталога."""

import re

PRODUCT_TYPES = {
    "server": "Сервер",
    "server_os": "Серверная операционная система",
    "server_software": "Программа для сервера",
    "server_power": "Блок питания для сервера",
    "antivirus": "Антивирус",
    "os": "Операционная система",
    "remote_access": "Программа для удалённого доступа",
    "online_meetings": "Сервис видеовстреч",
}

SERVER_PREFIX = re.compile(
    r"^(?:(?:rack|tower|blade)[-\s]*(?:сервер|server)|(?:стоечный )?сервер|микросервер)\s+",
    re.I,
)
RAM = re.compile(r"\b(\d+)\s*(?:GB|ГБ)\s+DDR[3-6]\b", re.I)
DISK = re.compile(r"\b(SSD|HDD)\s+(\d+(?:[.,]\d+)?)\s*(TB|GB|ТБ|ГБ)\b", re.I)
SOFTWARE_FIELDS = {
    "срок действия": "Лицензия",
    "платформа": "Платформа",
    "тип клиента": "Для",
    "язык интерфейса": "Язык",
}


def product_presentation(title, kind, category, rack_height, description):
    label = PRODUCT_TYPES.get(kind) or category.rsplit("/", 1)[-1].strip()
    highlights = []
    if kind == "server":
        title = SERVER_PREFIX.sub("", title, count=1) or title
        if rack_height is not None:
            label = "Стоечный сервер"
            highlights.append(f"Высота {rack_height}U")
        if memory := RAM.search(description):
            highlights.append(f"{memory[1]} ГБ оперативной памяти")
        for disk in list(DISK.finditer(description))[:2]:
            unit = "ТБ" if disk[3].upper() in {"TB", "ТБ"} else "ГБ"
            capacity = disk[2].replace(".", ",")
            drive = "Жёсткий диск" if disk[1].upper() == "HDD" else "SSD"
            highlights.append(f"{drive} на {capacity} {unit}")
    else:
        for field in description.split("•"):
            name, separator, value = field.partition(":")
            prefix = SOFTWARE_FIELDS.get(name.strip().casefold())
            value = value.strip()
            if separator and prefix and 0 < len(value) <= 64:
                highlights.append(f"{prefix} — {value}")
    return {"display_title": title, "display_category": label, "highlights": highlights[:4]}


def display_name(product):
    return product.get("display_title") or product["title"]
