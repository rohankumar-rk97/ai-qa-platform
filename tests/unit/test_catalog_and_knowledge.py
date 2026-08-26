from pathlib import Path

from backend.app.catalog import load_catalog
from backend.app.knowledge import list_knowledge_products, load_product_knowledge


def test_catalog_loads_seeded_tbo_map() -> None:
    catalog = load_catalog(Path("config/catalog/qa-catalog.yaml"))
    assert catalog.organization() == "TTL-TBOTECH"
    assert catalog.project() == "TBO-Charter 2024"
    assert "TTL-QA/tbo-playwright-automation" in catalog.allowed_repositories()
    assert "TTL-BE-Products/TripFE" in catalog.allowed_repositories()
    component = catalog.component_for_repository("TTL-BE-Products/TripFE")
    assert component is not None
    assert component.pack_key == "trips"


def test_knowledge_pack_trips_loads() -> None:
    products = list_knowledge_products(Path("config/knowledge"))
    assert "trips" in products
    pack = load_product_knowledge(Path("config/knowledge"), "trips")
    assert pack is not None
    assert pack.product == "trips"
    assert "Standing coverage" in pack.as_prompt_text() or pack.version
