"""Predefined product categories, shared by the exporter catalogue, the importer directory
and buyer matching. Each category lists the HS chapters it covers and a few plain keywords;
matching is deterministic: no random or invented matches."""

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Category:
    code: str
    label: str
    chapters: frozenset[int]
    keywords: frozenset[str]


def _chapters(*ranges: tuple[int, int] | int) -> frozenset[int]:
    out: set[int] = set()
    for item in ranges:
        if isinstance(item, tuple):
            out.update(range(item[0], item[1] + 1))
        else:
            out.add(item)
    return frozenset(out)


CATEGORIES: tuple[Category, ...] = (
    Category(
        "AGRICULTURE",
        "Agricultural products",
        _chapters((6, 14)),
        frozenset(
            {
                "rice",
                "wheat",
                "tea",
                "spice",
                "spices",
                "potato",
                "vegetable",
                "vegetables",
                "fruit",
                "fruits",
                "seed",
                "seeds",
                "grain",
                "maize",
                "lentil",
                "pulses",
            }
        ),
    ),
    Category(
        "FOOD",
        "Food & beverages",
        _chapters(2, 4, (15, 22)),
        frozenset(
            {
                "food",
                "biscuit",
                "biscuits",
                "juice",
                "oil",
                "sugar",
                "beverage",
                "snack",
                "snacks",
                "noodles",
                "confectionery",
                "dairy",
            }
        ),
    ),
    Category(
        "SEAFOOD",
        "Fish & seafood",
        _chapters(3),
        frozenset({"fish", "shrimp", "prawn", "prawns", "seafood", "crab", "hilsa"}),
    ),
    Category(
        "JUTE",
        "Jute & jute goods",
        frozenset(),
        frozenset({"jute", "hessian", "burlap", "gunny", "sacking"}),
    ),
    Category(
        "TEXTILES",
        "Textiles, yarn & fabric",
        _chapters((50, 60)),
        frozenset(
            {
                "cotton",
                "yarn",
                "fabric",
                "fabrics",
                "fibre",
                "fiber",
                "textile",
                "textiles",
                "denim",
                "polyester",
                "viscose",
                "thread",
            }
        ),
    ),
    Category(
        "GARMENTS",
        "Ready-made garments",
        _chapters((61, 63)),
        frozenset(
            {
                "garment",
                "garments",
                "shirt",
                "shirts",
                "t-shirt",
                "apparel",
                "knitwear",
                "sweater",
                "trouser",
                "trousers",
                "jacket",
                "jackets",
                "clothing",
                "hoodie",
            }
        ),
    ),
    Category(
        "LEATHER",
        "Leather & footwear",
        _chapters((41, 43), 64),
        frozenset({"leather", "shoe", "shoes", "footwear", "bag", "bags", "hide", "hides"}),
    ),
    Category(
        "PHARMA",
        "Pharmaceuticals",
        _chapters(30),
        frozenset(
            {
                "medicine",
                "medicines",
                "pharmaceutical",
                "pharmaceuticals",
                "drug",
                "drugs",
                "tablet",
                "tablets",
                "capsule",
                "api",
            }
        ),
    ),
    Category(
        "CHEMICALS",
        "Chemicals & dyes",
        _chapters((28, 29), (31, 38)),
        frozenset(
            {
                "chemical",
                "chemicals",
                "dye",
                "dyes",
                "fertilizer",
                "fertiliser",
                "pigment",
                "resin",
                "soda",
            }
        ),
    ),
    Category(
        "PLASTICS",
        "Plastics & rubber",
        _chapters(39, 40),
        frozenset({"plastic", "plastics", "rubber", "polymer", "pvc", "polythene"}),
    ),
    Category(
        "WOOD_PAPER",
        "Wood, paper & furniture",
        _chapters((44, 49), 94),
        frozenset({"wood", "timber", "paper", "furniture", "carton", "cartons", "board"}),
    ),
    Category(
        "CERAMICS",
        "Ceramics & glass",
        _chapters(69, 70),
        frozenset({"ceramic", "ceramics", "glass", "tile", "tiles", "tableware"}),
    ),
    Category(
        "METALS",
        "Metals & metal products",
        _chapters((72, 83)),
        frozenset({"steel", "iron", "aluminium", "aluminum", "copper", "metal", "metals"}),
    ),
    Category(
        "MACHINERY",
        "Machinery & equipment",
        _chapters(84),
        frozenset({"machine", "machinery", "machines", "equipment", "pump", "engine", "spare"}),
    ),
    Category(
        "ELECTRONICS",
        "Electronics & electrical",
        _chapters(85),
        frozenset({"electronic", "electronics", "electrical", "cable", "battery", "led", "phone"}),
    ),
    Category(
        "VEHICLES",
        "Vehicles & parts",
        _chapters((86, 89)),
        frozenset({"vehicle", "vehicles", "car", "motorcycle", "bicycle", "tyre", "tire"}),
    ),
    Category("OTHER", "Other", frozenset(), frozenset()),
)
BY_CODE: dict[str, Category] = {c.code: c for c in CATEGORIES}
BY_LABEL: dict[str, Category] = {c.label.lower(): c for c in CATEGORIES}
# HS headings for jute (5303 raw jute, 5307 jute yarn, 5310 woven jute, 6305 jute sacks).
_JUTE_HEADINGS = ("5303", "5307", "5310", "6305")

_STOPWORDS = frozenset(
    {
        "and",
        "the",
        "for",
        "with",
        "from",
        "of",
        "kg",
        "mt",
        "ton",
        "tons",
        "pcs",
        "grade",
        "quality",
        "new",
        "bulk",
        "per",
        "pack",
        "other",
        "import",
        "export",
        "goods",
        "product",
    }
)
_WORD = re.compile(r"[a-z][a-z\-]{2,}")


def category(value: str) -> Category | None:
    text = value.strip()
    return BY_CODE.get(text.upper()) or BY_LABEL.get(text.lower())


def tokens(text: str | None) -> set[str]:
    if not text:
        return set()
    return {w for w in _WORD.findall(text.lower()) if w not in _STOPWORDS}


def category_for(hs_code: str | None, text: str | None = None) -> Category | None:
    """The category an HS code (or failing that, a product description) falls in."""
    digits = re.sub(r"\D", "", hs_code or "")
    if len(digits) >= 4 and digits[:4] in _JUTE_HEADINGS:
        return BY_CODE["JUTE"]
    if len(digits) >= 2:
        chapter = int(digits[:2])
        for c in CATEGORIES:
            if chapter in c.chapters:
                return c
    words = tokens(text)
    for c in CATEGORIES:
        if words & c.keywords:
            return c
    return None
