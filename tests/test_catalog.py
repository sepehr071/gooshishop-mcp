import json
from urllib.parse import parse_qs, urlsplit

import pytest
from conftest import fixture

pytestmark = pytest.mark.anyio
SEARCH = "/api-frontend/search/search"
PRODUCT = "/api-frontend/product/getproductdetails/16742"
COMBINATIONS = "/api-frontend/product/getproductcombinations/16742"
QUOTE = "/api-frontend/product/productcombination"
RELATED = "/api-frontend/product/getrecommendedproducts"


async def test_nested_search_filters_and_cash_price(api, client):
    api[SEARCH] = fixture("search.json")
    args = {
        "query": "سامسونگ",
        "storage": "256gb",
        "sort": "popular",
        "min_price": 100000000,
        "max_price": 260000000,
        "limit": 1,
    }
    data = (await client.call_tool("gsh_search", args)).structured_content
    nested = urlsplit(api.params()["url"])
    assert nested.path == "/search" and not nested.netloc
    assert parse_qs(nested.query) == {
        "q": ["سامسونگ"],
        "in": ["stock"],
        "internalmemory": ["256gb"],
        "orderby": ["BestSelling"],
        "fromprice": ["100000000"],
        "toprice": ["260000000"],
    }
    assert data["total"] == 473 and data["page_size"] == 30
    assert len(data["products"]) == 1 and data["products"][0]["final_price"] == 234000000
    assert data["products"][0]["id"] == 16742
    assert data["products"][0]["url"].startswith("https://gooshishop.com/gsp-16742/")


async def test_query_is_only_one_encoded_value_and_offset_is_local(api, client):
    api[SEARCH] = fixture("search.json")
    term = "a&in=stock?brand=other"
    data = (
        await client.call_tool("gsh_search", {"query": term, "in_stock_only": False, "offset": 1})
    ).structured_content
    assert parse_qs(urlsplit(api.params()["url"]).query) == {"q": [term]}
    assert data["products"][0]["id"] == 18705


async def test_price_and_available_filter_are_enforced_locally(api, client):
    response = fixture("search.json")
    response["result"]["Products"][0]["StockAvailabilityType"] = "OutOfStock"
    api[SEARCH] = response
    result = await client.call_tool("gsh_search", {"query": "سامسونگ", "min_price": 190000000})
    assert result.structured_content["products"] == []


async def test_storage_and_category_counts(api, client):
    api[SEARCH] = fixture("search.json")
    data = (await client.call_tool("gsh_filters", {"query": "سامسونگ"})).structured_content
    assert data["storage"][0]["value"] == "256gb" and data["storage"][0]["count"] == 27
    assert data["categories"][0]["count"] == 381 and data["price_range"]["min"] == 60000


async def test_product_and_specification_lookup_share_raw_model(api, client):
    api[PRODUCT] = fixture("product.json")
    args = {"product_id": 16742}
    product = (await client.call_tool("gsh_product", args)).structured_content
    assert api.params() == {"priceType": "Normal"}
    assert product["id"] == 16742 and product["final_price"] == 234000000
    assert product["selected"]["Color"] == "خاکستری تیره (Graphite)"
    specs = (await client.call_tool("gsh_specs", args | {"contains": "داخلی"})).structured_content
    assert specs["specifications"] == [{"group": "حافظه", "name": "حافظه داخلی", "value": "256 گیگابایت"}]
    assert len(api.calls) == 1


async def test_preselection_requires_a_boolean_flag(api, client):
    model = fixture("product.json")
    color = model["product_details_model"]["product_attributes"][0]
    color["values"][1]["is_pre_selected"] = "false"
    api[PRODUCT] = model
    result = await client.call_tool("gsh_product", {"product_id": 16742})
    assert "Color" not in result.structured_content["selected"]
    assert result.structured_content["selected"]["Guarantee"]


async def test_available_color_and_warranty_pairs(api, client):
    api[PRODUCT] = fixture("product.json")
    api[COMBINATIONS] = fixture("combinations.json")
    variants = (await client.call_tool("gsh_variants", {"product_id": 16742})).structured_content["variants"]
    assert len(variants) == 2
    assert variants[0]["Color"] == "خاکستری (Gray)"
    assert variants[1]["Guarantee"] == "گارانتی 18 ماهه شرکتی"
    assert [v["color_id"] for v in variants] == [43582, 43645]
    assert all(v["guarantee_id"] == 42501 for v in variants)


async def test_selected_offer_matches_color_and_excludes_installments(api, client):
    api[PRODUCT] = fixture("product.json")
    api[COMBINATIONS] = fixture("combinations.json")
    offers = {
        43582: ("کارون آرام", 237556000, "خاکستری (Gray)"),
        43645: ("گوشی\u200cشاپ", 234000000, "خاکستری تیره (Graphite)"),
    }
    for color, (seller, price, label) in offers.items():
        quote = fixture("quote.json")
        quote["result"]["sale_methods"][1].update(vendor_name=seller, final_price=price)
        api[QUOTE] = quote
        args = {"product_id": 16742, "color_id": color, "guarantee_id": 42501}
        result = await client.call_tool("gsh_product", args)
        assert not result.is_error, result.content
        product = result.structured_content
        assert product["selected"] == {"Color": label, "Guarantee": "گارانتی 18 ماهه شرکتی"}
        assert product["seller"] == seller and product["final_price"] == price
        assert product["original_price"] is None
        request = api.calls[-1]
        assert request.method == "POST" and request.url.path == QUOTE
        assert api.params() == {"priceType": "Normal"}
        assert json.loads(request.content) == {
            "product_id": 16742,
            "color": color,
            "guarantee": 42501,
            "load_picture": True,
        }
    assert len(api.calls) == 4  # Details and availability are shared. Each offer has its own quote.


async def test_offer_requires_available_pair(api, client):
    for partial in [{"color_id": 43582}, {"guarantee_id": 42501}, {"color_id": False, "guarantee_id": 42501}]:
        assert (await client.call_tool("gsh_product", {"product_id": 16742, **partial})).is_error
    assert not api.calls
    api[PRODUCT] = fixture("product.json")
    api[COMBINATIONS] = fixture("combinations.json")
    for invalid in [42496, 99999]:
        args = {"product_id": 16742, "color_id": invalid, "guarantee_id": 42501}
        assert (await client.call_tool("gsh_product", args)).is_error
    assert len(api.calls) == 2 and all(r.method == "GET" for r in api.calls)


@pytest.mark.parametrize("reason", ["failed", "sold_out", "installments", "disallowed", "invalid_price"])
async def test_invalid_offer_never_falls_back_to_default(api, client, reason):
    api[PRODUCT] = fixture("product.json")
    api[COMBINATIONS] = fixture("combinations.json")
    quote = fixture("quote.json")
    selected = quote["result"]["sale_methods"][1]
    if reason == "failed":
        quote["success"] = False
    elif reason == "sold_out":
        quote["result"]["stock_availability_type"] = "OutOfStock"
    elif reason == "installments":
        selected["sale_method_type"] = "Installment"
    elif reason == "disallowed":
        selected["allowed"] = False
    else:
        selected["final_price"] = True
    api[QUOTE] = quote
    args = {"product_id": 16742, "color_id": 43582, "guarantee_id": 42501}
    assert (await client.call_tool("gsh_product", args)).is_error
    assert api.calls[-1].url.path == QUOTE


async def test_related_keys_differ_from_search(api, client):
    api[RELATED] = fixture("related.json")
    result = (await client.call_tool("gsh_related", {"product_id": 16742})).structured_content
    assert api.params() == {"productId": "16742"}
    assert result["products"][0]["id"] == 31943 and result["products"][0]["final_price"] == 208005000


async def test_reject_bad_queries_and_invalid_links(api, client):
    for args in [
        {"query": "x", "min_price": 100, "max_price": 30},
        {"query": "x", "storage": "&category=123"},
        {"query": "x", "offset": 35},
    ]:
        assert (await client.call_tool("gsh_search", args)).is_error
    assert (await client.call_tool("gsh_product", {"product_id": "../cart"})).is_error
    assert not api.calls
    model = fixture("product.json")
    model["product_details_model"]["se_name"] = "https://example.org/a"
    api[PRODUCT] = model
    assert (await client.call_tool("gsh_product", {"product_id": 16742})).is_error
    api[SEARCH] = {"success": False, "result": None}
    assert (await client.call_tool("gsh_search", {"query": "x"})).is_error


async def test_empty_results_and_unknown_status(api, client):
    api[SEARCH] = {"success": True, "result": {"Products": [], "TotalHits": 0}}
    assert (await client.call_tool("gsh_search", {"query": "x"})).structured_content["products"] == []
    api[PRODUCT] = {"product_details_model": {"id": 16743}}
    assert (await client.call_tool("gsh_product", {"product_id": 16742})).is_error
