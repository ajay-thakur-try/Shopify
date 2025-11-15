# app.py
from fastapi import FastAPI, HTTPException, Body
from pydantic import BaseModel
from typing import List, Optional
from utils import load_json, log
from shopify_client import fetch_all
from dotenv import load_dotenv
import os

# ensure .env loaded
load_dotenv()

app = FastAPI(title="Shopify Sync API")

class SyncRequest(BaseModel):
    endpoints: Optional[List[str]] = None
    full_refresh: Optional[bool] = False

@app.get("/")
def root():
    return {"message": "Shopify Sync API running"}

@app.get("/data/{endpoint}")
def get_data(endpoint: str):
    payload = load_json(f"{endpoint}.json")
    if payload is None:
        raise HTTPException(status_code=404, detail=f"No stored data for endpoint: {endpoint}")
    # Extract the actual data from the wrapper
    return payload.get("data", payload) if isinstance(payload, dict) and "data" in payload else payload

@app.post("/sync")
def post_sync(body: SyncRequest = Body(...)):
    """
    Trigger a sync. Body: {"endpoints":["products","orders"], "full_refresh": true}
    If endpoints omitted, will sync all configured endpoints.
    """
    endpoints = body.endpoints
    full_refresh = body.full_refresh
    log(f"API /sync called. endpoints={endpoints} full_refresh={full_refresh}")
    try:
        results = fetch_all(endpoints=endpoints, full_refresh=full_refresh)
        return {"status": "ok", "counts": {k: len(v) for k, v in results.items()}}
    except Exception as e:
        log(f"[ERROR] /sync exception: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/sync/{endpoint}")
def sync_single(endpoint: str):
    """
    Convenience GET route for single-endpoint sync (keeps compatibility with previous usage).
    Example: GET /sync/products
    """
    log(f"API /sync/{endpoint} called")
    try:
        results = fetch_all(endpoints=[endpoint], full_refresh=False)
        # fetch_all will save files and return dict
        count = len(results.get(endpoint, []))
        return {"status": "ok", "endpoint": endpoint, "count": count}
    except Exception as e:
        log(f"[ERROR] /sync/{endpoint} exception: {e}")
        raise HTTPException(status_code=500, detail=str(e))
