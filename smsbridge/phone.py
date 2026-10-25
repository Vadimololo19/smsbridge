"""Нормализация телефонных номеров в E.164.

Один и тот же человек, записанный как 89161234567, +7 916 123-45-67
и 9161234567, обязан попасть в один диалог. Иначе треды размножаются.
"""

from __future__ import annotations


def normalize_phone(raw: str | None, country_code: int = 7) -> str | None:
    if not raw:
        return None
    raw = str(raw).strip()
    digits = "".join(ch for ch in raw if ch.isdigit())
    if not digits:
        return None

    explicit_plus = raw.startswith("+")
    cc = str(country_code)

    if explicit_plus:
        return "+" + digits

    # 8XXXXXXXXXX (национальный формат РФ/КЗ) -> +7XXXXXXXXXX
    if cc == "7" and len(digits) == 11 and digits[0] in "78":
        return "+7" + digits[1:]

    # 10 цифр без кода страны
    if len(digits) == 10:
        return "+" + cc + digits

    # уже с кодом страны, но без плюса
    if digits.startswith(cc) and len(digits) == len(cc) + 10:
        return "+" + digits

    return "+" + digits
