import pytest

pytestmark = [pytest.mark.anyio, pytest.mark.live]


async def call(client, name, **args):
    result = await client.call_tool(name, args)
    assert not result.is_error, result.content[0].text
    return result.structured_content


async def test_live_device_details_and_variants(client):
    data = await call(client, "gsh_search", query="سامسونگ", limit=4)
    assert data["total"] > 0
    device = data["products"][0]
    detail = await call(client, "gsh_product", product_id=device["id"])
    assert device["url"] == detail["url"] and detail["in_stock"] and detail["final_price"] > 0
    specs = await call(client, "gsh_specs", product_id=detail["id"], limit=3)
    assert 0 < len(specs["specifications"]) <= 3
    variants = await call(client, "gsh_variants", product_id=detail["id"])
    assert variants["variants"]
    variant = variants["variants"][0]
    selected = await call(
        client,
        "gsh_product",
        product_id=detail["id"],
        color_id=variant["color_id"],
        guarantee_id=variant["guarantee_id"],
    )
    assert selected["seller"] and selected["final_price"] > 0 and selected["in_stock"]
    assert selected["selected"] == {key: variant[key] for key in ("Color", "Guarantee")}
    related = await call(client, "gsh_related", product_id=detail["id"], limit=3)
    assert 0 < len(related["products"]) <= 3


async def test_live_filter_order_and_pagination(client):
    filters = await call(client, "gsh_filters", query="سامسونگ")
    assert any(option["value"] == "256gb" for option in filters["storage"])
    result = await call(client, "gsh_search", query="سامسونگ", storage="256gb", sort="cheapest", limit=4)
    prices = [card["final_price"] for card in result["products"]]
    assert prices and prices == sorted(prices)
    second = await call(client, "gsh_search", query="سامسونگ", page=2, limit=2)
    assert second["page"] == 2 and second["products"]
