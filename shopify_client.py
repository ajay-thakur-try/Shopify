# shopify_client.py
import os
from typing import List, Dict, Any, Optional
import httpx
from dotenv import load_dotenv
from utils import log, save_json, load_last_sync, save_last_sync, iso_now

load_dotenv()  # loads .env in project root

SHOP_URL = os.getenv("SHOPIFY_STORE_URL")  # must include https://example.myshopify.com
ACCESS_TOKEN = os.getenv("SHOPIFY_ACCESS_TOKEN")
API_VERSION = os.getenv("SHOPIFY_API_VERSION", "2024-10")

if not SHOP_URL:
    log("ERROR: SHOPIFY_STORE_URL missing in .env")
if not ACCESS_TOKEN:
    log("ERROR: SHOPIFY_ACCESS_TOKEN missing in .env")

HEADERS = {
    "Content-Type": "application/json",
    "X-Shopify-Access-Token": ACCESS_TOKEN,
}

# endpoints we support (adjust/remove if needed)
ENDPOINTS = {
    "products": "products.json",
    "customers": "customers.json",
    "orders": "orders.json",
    "locations": "locations.json",
    "price_rules": "price_rules.json",
    "collects": "collects.json",
    "themes": "themes.json",
    "shipping_zones": "shipping_zones.json",
    # nested endpoints (fetched per order) will be handled separately
    "transactions": "transactions.json",
    "refunds": "refunds.json",
    "fulfillments": "fulfillments.json",
    "inventory_items": "inventory_items.json",
}

PAGE_LIMIT = 250  # Shopify REST max per page

def build_url(path: str) -> str:
    """
    path e.g. "products.json" or "orders/{id}/transactions.json"
    SHOP_URL must include scheme.
    """
    shop = SHOP_URL.rstrip("/")
    return f"{shop}/admin/api/{API_VERSION}/{path}"

def parse_link_header(link: str) -> Optional[str]:
    """
    Return rel="next" URL if present in Link header.
    """
    if not link:
        return None
    parts = link.split(",")
    for p in parts:
        if 'rel="next"' in p:
            # <url>; rel="next"
            url = p.split(";")[0].strip()
            if url.startswith("<") and url.endswith(">"):
                return url[1:-1]
    return None

def fetch_top_level(endpoint: str, updated_at_min: Optional[str] = None) -> List[Dict[str, Any]]:
    """
    Synchronous fetch (called from FastAPI threadpool). Returns list of records.
    Skips if endpoint returns 404/422 with logging.
    """
    path = ENDPOINTS.get(endpoint)
    if not path:
        log(f"[WARN] Unknown endpoint requested: {endpoint}")
        return []

    url = build_url(path)
    params = {"limit": PAGE_LIMIT}
    if updated_at_min:
        params["updated_at_min"] = updated_at_min

    records: List[Dict[str, Any]] = []
    with httpx.Client(headers=HEADERS, timeout=30.0) as client:
        while url:
            try:
                resp = client.get(url, params=params)
            except Exception as e:
                log(f"[ERROR] network error fetching {endpoint}: {e}")
                break

            if resp.status_code == 200:
                j = resp.json()
                # key: commonly same as endpoint name, but safety:
                key = endpoint if endpoint in j else next(iter(j.keys()), None)
                data = j.get(key, [])
                records.extend(data)
                next_url = parse_link_header(resp.headers.get("link", ""))
                url = next_url
                params = None  # subsequent pages use next_url which already has query
            elif resp.status_code == 404:
                log(f"[SKIP] {endpoint}: 404 Not Found")
                break
            elif resp.status_code == 422:
                log(f"[SKIP] {endpoint}: 422 Unprocessable Entity")
                break
            elif resp.status_code in (401, 403):
                log(f"[ERROR] {endpoint}: auth/permission error {resp.status_code} - {resp.text}")
                break
            else:
                log(f"[ERROR] {endpoint}: HTTP {resp.status_code} - {resp.text}")
                break
    log(f"  → fetched {len(records)} records for {endpoint}")
    return records

def fetch_per_order(nested_name: str, orders: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Fetch nested endpoints per order, e.g. orders/{id}/transactions.json
    """
    all_items = []
    with httpx.Client(headers=HEADERS, timeout=30.0) as client:
        for order in orders:
            order_id = order.get("id")
            if not order_id:
                continue
            url = build_url(f"orders/{order_id}/{nested_name}.json")
            try:
                resp = client.get(url)
            except Exception as e:
                log(f"[WARN] network error for {nested_name} on order {order_id}: {e}")
                continue

            if resp.status_code == 200:
                j = resp.json()
                key = nested_name if nested_name in j else next(iter(j.keys()), None)
                items = j.get(key, [])
                for it in items:
                    it["_shopify_order_id"] = order_id
                all_items.extend(items)
            elif resp.status_code == 404:
                # no nested records for that order
                continue
            else:
                log(f"[WARN] {nested_name} for order {order_id}: HTTP {resp.status_code}")
    log(f"  → fetched {len(all_items)} records for nested {nested_name}")
    return all_items

def collect_inventory_item_ids_from_products(products: List[Dict[str, Any]]) -> List[int]:
    ids = []
    for p in products:
        for v in p.get("variants", []):
            iid = v.get("inventory_item_id")
            if iid:
                ids.append(iid)
    # unique
    return list(dict.fromkeys(ids))

def fetch_inventory_items_by_ids(ids: List[int]) -> List[Dict[str, Any]]:
    if not ids:
        log("[SKIP] inventory_items: no ids to fetch")
        return []
    all_items = []
    CHUNK = 50
    with httpx.Client(headers=HEADERS, timeout=30.0) as client:
        for i in range(0, len(ids), CHUNK):
            chunk = ids[i:i+CHUNK]
            params = {"ids": ",".join(map(str, chunk))}
            url = build_url("inventory_items.json")
            try:
                resp = client.get(url, params=params)
            except Exception as e:
                log(f"[WARN] inventory_items network error: {e}")
                continue
            if resp.status_code == 200:
                j = resp.json()
                items = j.get("inventory_items", [])
                all_items.extend(items)
            else:
                log(f"[WARN] inventory_items chunk HTTP {resp.status_code}")
    log(f"  → fetched {len(all_items)} inventory_items")
    return all_items

def fetch_all(endpoints: Optional[List[str]] = None, full_refresh: bool = False) -> Dict[str, List[Dict[str, Any]]]:
    """
    Fetch many endpoints synchronously. Returns dict endpoint->records.
    If endpoints is None, runs over ENDPOINTS keys.
    """
    since = None if full_refresh else load_last_sync()
    chosen = endpoints or list(ENDPOINTS.keys())
    results: Dict[str, List[Dict[str, Any]]] = {}

    # Always fetch orders early if nested endpoints will be requested
    if "orders" in chosen or any(name in ("transactions", "refunds", "fulfillments") for name in chosen):
        orders = fetch_top_level("orders", updated_at_min=since)
        results["orders"] = orders

    for name in chosen:
        if name == "orders":
            continue
        if name not in ENDPOINTS:
            log(f"[WARN] skipping unknown endpoint '{name}'")
            continue
        if name in ("transactions", "refunds", "fulfillments"):
            # nested: use orders list
            orders_list = results.get("orders", [])
            recs = fetch_per_order(name, orders_list)
            results[name] = recs
        elif name == "inventory_items":
            # build ids from products
            products_list = results.get("products")
            if not products_list:
                products_list = fetch_top_level("products", updated_at_min=since)
                results["products"] = products_list
            ids = collect_inventory_item_ids_from_products(products_list)
            recs = fetch_inventory_items_by_ids(ids)
            results[name] = recs
        else:
            recs = fetch_top_level(name, updated_at_min=since)
            results[name] = recs

    # Save files (one per endpoint)
    for k, v in results.items():
        save_json(f"{k}.json", v)

    # update last sync timestamp
    save_last_sync(iso_now())
    return results
