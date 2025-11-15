# utils.py
import json
from pathlib import Path
from datetime import datetime, timezone
from typing import Any

DATA_DIR = Path("data")
DATA_DIR.mkdir(exist_ok=True)

LAST_SYNC_FILE = DATA_DIR / "last_sync.json"
LOG_FILE = Path("sync_log.txt")

def iso_now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat()

def save_json(filename: str, data: Any) -> None:
    """
    Save a file under data/ with a wrapper of timestamp + data.
    filename may be e.g. "products.json" or a path under data/.
    """
    if not filename.startswith(str(DATA_DIR)):
        path = DATA_DIR / filename
    else:
        path = Path(filename)
    payload = {"timestamp": iso_now(), "data": data}
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

def load_json(filename: str):
    path = DATA_DIR / filename
    if not path.exists():
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None

def save_last_sync(ts: str):
    LAST_SYNC_FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(LAST_SYNC_FILE, "w", encoding="utf-8") as f:
        json.dump({"last_sync": ts}, f, indent=2)

def load_last_sync() -> str | None:
    if not LAST_SYNC_FILE.exists():
        return None
    try:
        with open(LAST_SYNC_FILE, "r", encoding="utf-8") as f:
            d = json.load(f)
            return d.get("last_sync")
    except Exception:
        return None

def log(msg: str) -> None:
    ts = iso_now()
    line = f"[{ts}] {msg}"
    print(line)
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass
