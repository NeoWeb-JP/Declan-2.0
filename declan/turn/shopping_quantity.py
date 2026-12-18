"""How much of a shopping list item to buy: "2 milk", "500g mince", "two tins of beans", "eggs x 12"."""
import re

MAX_LENGTH = 20
_NUMBERS = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
            "twelve": 12}
_N = rf"(?P<n>\d{{1,4}}(?:\.\d{{1,2}})?|{'|'.join(_NUMBERS)})"
_WEIGHTS = {"kg", "g", "ml", "l"}
_UNITS = (r"kg|g|ml|l|litres?|liters?|pints?|packs?|packets?|multipacks?|tins?|cans?|bottles?|bags?|box(?:es)?|"
          r"jars?|loaf|loaves|bunch(?:es)?|tubs?|punnets?|cartons?|rolls?|dozen")
_TIMES = re.compile(rf"{_N}\s*[x\u00d7]\s+(?P<name>.+)", re.IGNORECASE)
_TIMES_AFTER = re.compile(rf"(?P<name>.+?)\s+[x\u00d7]\s*{_N}", re.IGNORECASE)
_WITH_UNIT = re.compile(rf"{_N}\s*(?P<unit>{_UNITS})\s+(?:of\s+)?(?P<name>.+)", re.IGNORECASE)
# A bare number, but not where it's part of the name: "7 Up", "3 ply tissues", "five spice", "four cheese pizza".
_BARE = re.compile(rf"{_N}\s+(?P<name>(?!(?:ply|inch|volt|watt|amp|day|year|star|way|spice|cheese|bean|seeds?|"
                   r"grain|in|percent|up)\b)[a-z].*)", re.IGNORECASE)
_AMOUNT = re.compile(r"(\d+(?:\.\d+)?)\s*([a-z]*)", re.IGNORECASE)


def split(text):
    """("Milk text", quantity): the quantity is "" when none was given."""
    for pattern in (_TIMES, _TIMES_AFTER, _WITH_UNIT, _BARE):
        found = pattern.fullmatch(text.strip())
        if not found or not re.search(r"[^\W\d]", found["name"]):
            continue
        if pattern is _BARE and len(found["n"]) > 2 and found["n"].isdigit():
            continue
        number = str(_NUMBERS.get(found["n"].casefold(), found["n"]))
        unit = (found.groupdict().get("unit") or "").casefold()
        return found["name"], number + (unit if unit in _WEIGHTS else f" {unit}" if unit else "")
    return text, ""


def tidy(quantity):
    """A quantity as it's kept. One of something is just the item."""
    quantity = " ".join(quantity.split()) if isinstance(quantity, str) else None
    if quantity is None or len(quantity) > MAX_LENGTH or any(ord(ch) < 32 for ch in quantity):
        raise ValueError(f"A quantity can be up to {MAX_LENGTH} characters.")
    return "" if quantity in ("0", "1") else quantity


def combine(current, more):
    """What to buy when ``more`` is added to ``current``: 2 and 3 make 5, 500g and 250g make 750g."""
    if not current or not more:
        return current or more
    old, new = _AMOUNT.fullmatch(current), _AMOUNT.fullmatch(more)
    if old and new and old[2].casefold().rstrip("s") == new[2].casefold().rstrip("s"):
        unit = max(old[2], new[2], key=len)
        return f"{float(old[1]) + float(new[1]):g}" + (unit if unit in _WEIGHTS or not unit else f" {unit}")
    both = f"{current} + {more}"
    return both if len(both) <= MAX_LENGTH else more
