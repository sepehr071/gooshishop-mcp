"""GooshiShop public search, cash offers, technical fields and variant stock."""

import asyncio
from typing import Annotated, Literal
from urllib.parse import quote, unquote, urlencode

from pydantic import Field

from .http import BASE, ApiError, api, quote_product
from .registry import tool

ROOT = "/api-frontend"
ORDERS = {
    "cheapest": "PriceAscending",
    "expensive": "PriceDescending",
    "latest": "Latest",
    "popular": "BestSelling",
    "views": "MostViewed",
}
Query = Annotated[
    str, Field(pattern=r"\S", min_length=1, max_length=100, description="Product name or model, e.g. سامسونگ.")
]
ProductID = Annotated[int, Field(ge=1, le=2147483647, description="Product ID from gsh_search or gsh_related.")]
Limit = Annotated[int, Field(ge=1, le=30, description="Maximum number of returned items.")]


def _cash(value: float | None) -> int | None:
    if type(value) is int or (isinstance(value, float) and value.is_integer()):
        return int(value) if value > 0 else None
    return None


def _item(row: dict, *, search: bool = False) -> dict:
    # Search cards use PascalCase. Product and related endpoints use snake_case.
    identifier = row.get("Id" if search else "id")
    path = unquote(row.get("SeName" if search else "se_name") or "")
    prefix = f"gsp-{identifier}/"
    slug = path.removeprefix(prefix)
    name = row.get("Name" if search else "name")
    if (
        not name
        or not isinstance(identifier, int)
        or not path.startswith(prefix)
        or slug in {"", ".", ".."}
        or any(c in slug for c in "/?#\\")
    ):
        raise ApiError("GooshiShop did not provide a matching product link.")
    prices = row.get("ProductPrice" if search else "product_price") or {}
    available = row.get("StockAvailabilityType" if search else "stock_availability_type") == "InStock"
    current = prices.get("PriceValue" if search else "price_value")
    original = prices.get("OldPriceValue" if search else "old_price_value")
    return {
        "id": identifier,
        "title": name.strip(),
        "title_en": row.get("NameEn" if search else "name_en"),
        "url": BASE + "/" + prefix + quote(slug, safe="-_"),
        "in_stock": available,
        "original_price": _cash(original),
        "final_price": _cash(current) if available else None,
    }


async def _search(query: str, options: dict) -> dict:
    path = "/search?" + urlencode({"q": query.strip(), **options})
    data = await api(ROOT + "/search/search", {"url": path})
    if not isinstance(data, dict) or data.get("success") is not True or not isinstance(data.get("result"), dict):
        raise ApiError("GooshiShop could not return a search response.")
    result = data["result"]
    if not isinstance(result.get("Products"), list):
        raise ApiError("Unrecognized GooshiShop results.")
    return result


@tool("Search GooshiShop products")
async def gsh_search(
    query: Query,
    sort: Literal["default", "cheapest", "expensive", "latest", "popular", "views"] = "default",
    storage: Annotated[
        str | None,
        Field(pattern=r"^[a-z0-9._-]{1,30}$", description="Internal memory code from gsh_filters, e.g. 256gb."),
    ] = None,
    min_price: Annotated[int | None, Field(ge=0, description="Minimum Toman.")] = None,
    max_price: Annotated[int | None, Field(ge=1, description="Maximum Toman.")] = None,
    in_stock_only: bool = True,
    page: Annotated[int, Field(ge=1, le=500, description="Store page starting at 1, normally 30 cards per page.")] = 1,
    offset: Annotated[int, Field(ge=0, le=29, description="Cards to skip within this page.")] = 0,
    limit: Limit = 10,
) -> dict:
    """Search devices by name and optionally storage and budget. Matches can be approximate.

    Listing prices can refer to a different color. Check a pair from gsh_variants with gsh_product.
    """
    if min_price is not None and max_price is not None and min_price > max_price:
        raise ApiError("Minimum price cannot exceed maximum price.")
    options = {
        "orderby": ORDERS.get(sort),
        "in": "stock" if in_stock_only else None,
        "page": page if page > 1 else None,
        "internalmemory": storage,
        "fromprice": min_price,
        "toprice": max_price,
    }
    result = await _search(query, {k: v for k, v in options.items() if v is not None})
    products = []
    for row in result["Products"][offset : offset + limit]:
        card = _item(row, search=True)
        if in_stock_only and not card["in_stock"]:
            continue
        price = card["final_price"]
        if min_price is not None and (not price or price < min_price):
            continue
        if max_price is not None and (not price or price > max_price):
            continue
        products.append(card)
    return {
        "page": result.get("PageNumber", page),
        "pages": result.get("TotalPages"),
        "page_size": result.get("PageSize"),
        "total": result.get("TotalHits"),
        "offset": offset,
        "products": products,
    }


@tool("GooshiShop filters and storage IDs")
async def gsh_filters(query: Query, in_stock_only: bool = True, limit: Limit = 15) -> dict:
    """List storage codes, category counts and Toman price range for a keyword."""
    data = await _search(query, {"in": "stock"} if in_stock_only else {})
    facets = {f.get("EnglishName"): f.get("Values") or [] for f in (data.get("Facets") or [])}
    prices = data.get("AvailablePriceFilter") or {}
    return {
        "price_range": {"min": _cash(prices.get("From")), "max": _cash(prices.get("To"))},
        **{
            name: [
                {"value": v.get("EnglishValue"), "name": v.get("PersianValue"), "count": v.get("Count")}
                for v in facets.get(source, [])[:limit]
            ]
            for name, source in (("storage", "internalmemory"), ("categories", "category"))
        },
    }


async def _product(product_id: int) -> dict:
    data = await api(f"{ROOT}/product/getproductdetails/{product_id}", {"priceType": "Normal"})
    row = data.get("product_details_model") if isinstance(data, dict) else None
    if not isinstance(row, dict) or row.get("id") != product_id or row.get("price_type") != "Normal":
        raise ApiError("GooshiShop could not confirm the requested retail offer. Check the ID in gsh_search.")
    return row


def _label(value: dict) -> str:
    return value.get("display_name") or value.get("name") or ""


@tool("GooshiShop cash price and selected options")
async def gsh_product(
    product_id: ProductID,
    color_id: Annotated[
        int | None, Field(strict=True, ge=1, le=2147483647, description="Color ID from gsh_variants.")
    ] = None,
    guarantee_id: Annotated[
        int | None,
        Field(strict=True, ge=1, le=2147483647, description="Warranty ID paired with this color in gsh_variants."),
    ] = None,
) -> dict:
    """Read the catalog's preselected offer, or supply both IDs from gsh_variants for an exact cash quote in Toman.

    The page may initially display a different color. Financing and optional insurance are excluded.
    """
    if (color_id is None) != (guarantee_id is None):
        raise ApiError("Provide both color_id and guarantee_id from the same gsh_variants row.")
    if color_id is not None and guarantee_id is not None:
        model, variants = await _variants(product_id)
        pair = next(
            (v for v in variants if v.get("color_id") == color_id and v.get("guarantee_id") == guarantee_id), None
        )
        if not pair:
            raise ApiError("This color and warranty pair is unavailable. Check gsh_variants.")
        card = _item(model)
        data = await quote_product(product_id, color_id, guarantee_id)
        result = data.get("result") if isinstance(data, dict) and data.get("success") is True else None
        if not isinstance(result, dict) or result.get("stock_availability_type") != "InStock":
            raise ApiError("GooshiShop could not confirm stock for this selection. Check gsh_variants.")
        cash = next(
            (
                row
                for row in result.get("sale_methods") or []
                if isinstance(row, dict)
                and row.get("sale_method_type") == "Cash"
                and row.get("allowed") is True
                and row.get("is_buy_box_winner") is True
            ),
            {},
        )
        price = _cash(cash.get("final_price"))
        original = _cash(cash.get("price_without_discounts"))
        if not price or not cash.get("vendor_name"):
            raise ApiError("GooshiShop could not confirm a cash seller and price for this selection.")
        return {
            **card,
            "in_stock": True,
            "original_price": original if original and original > price else None,
            "final_price": price,
            "seller": cash["vendor_name"],
            "selected": {"Color": pair["Color"], "Guarantee": pair["Guarantee"]},
        }
    model = await _product(product_id)
    selected = {
        a["name"]: _label(v)
        for a in (model.get("product_attributes") or [])
        for v in (a.get("values") or [])
        if v.get("is_pre_selected") is True
    }
    return {**_item(model), "seller": (model.get("product_price") or {}).get("vendor_name"), "selected": selected}


@tool("GooshiShop technical specifications")
async def gsh_specs(
    product_id: ProductID,
    contains: Annotated[
        str | None, Field(pattern=r"\S", max_length=100, description="Part of a group, property or value, e.g. حافظه.")
    ] = None,
    page: Annotated[int, Field(ge=1, le=50)] = 1,
    limit: Annotated[int, Field(ge=1, le=80)] = 35,
) -> dict:
    """Filter hardware specifications by label, group or value. Results follow the store’s order."""
    model = await _product(product_id)
    specs = []
    for group in (model.get("product_specification_model") or {}).get("groups") or []:
        for field in group.get("attributes") or []:
            value = "، ".join(str(v["value_raw"]) for v in (field.get("values") or []) if v.get("value_raw"))
            row = {"group": group.get("name") or "", "name": field.get("name") or "", "value": value[:450]}
            if value and (not contains or contains.strip().casefold() in " ".join(row.values()).casefold()):
                specs.append(row)
    start = (page - 1) * limit
    return {"id": product_id, "page": page, "total": len(specs), "specifications": specs[start : start + limit]}


async def _variants(product_id: int) -> tuple[dict, list[dict]]:
    model, combos = await asyncio.gather(
        _product(product_id), api(f"{ROOT}/product/getproductcombinations/{product_id}")
    )
    if not isinstance(combos, list):
        raise ApiError("No recognizable GooshiShop variant data.")
    lookup = {
        (a["id"], v["id"]): (a["name"], _label(v))
        for a in (model.get("product_attributes") or [])
        for v in (a.get("values") or [])
    }
    variants = []
    for row in combos:
        if row.get("in_stock") is not True:
            continue
        keys = [(a.get("id"), value) for a in (row.get("attributes") or []) for value in a.get("value_ids") or []]
        if keys and all(key in lookup for key in keys):
            labels = dict(lookup[key] for key in keys)
            ids = {lookup[key][0]: key[1] for key in keys}
            if len(keys) == 2 and ids.keys() == {"Color", "Guarantee"}:
                labels.update(color_id=ids["Color"], guarantee_id=ids["Guarantee"])
            variants.append(labels)
    return model, variants


@tool("GooshiShop available variants")
async def gsh_variants(product_id: ProductID, limit: Limit = 15) -> dict:
    """List available combinations. Pass a row's color_id and guarantee_id to gsh_product for that offer."""
    _, variants = await _variants(product_id)
    return {"id": product_id, "total": len(variants), "variants": variants[:limit]}


@tool("GooshiShop related products")
async def gsh_related(product_id: ProductID, limit: Limit = 6) -> dict:
    """Find alternatives from the product’s recommendation shelf."""
    data = await api(ROOT + "/product/getrecommendedproducts", {"productId": product_id})
    if not isinstance(data, dict) or data.get("success") is not True or not isinstance(data.get("result"), list):
        raise ApiError("No recognizable GooshiShop recommendations.")
    return {"id": product_id, "products": [_item(card) for card in data["result"][:limit]]}
