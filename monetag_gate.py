import json
import secrets
import threading
import time
from pathlib import Path


STORE_PATH = Path(__file__).resolve().parent / "monetag_gate_store.json"
MAX_AGE_SECONDS = 24 * 60 * 60
_LOCK = threading.Lock()


def _load():
    try:
        data = json.loads(STORE_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return {}


def _save(data):
    temp = STORE_PATH.with_suffix(".tmp")
    temp.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
    temp.replace(STORE_PATH)


def _prune(data):
    cutoff = time.time() - MAX_AGE_SECONDS
    return {
        token: record for token, record in data.items()
        if float(record.get("created_at", 0)) >= cutoff
    }


def create_gate(user_id: int, payload: str) -> str:
    token = secrets.token_urlsafe(18)
    with _LOCK:
        data = _prune(_load())
        data[token] = {
            "user_id": int(user_id),
            "payload": payload,
            "created_at": time.time(),
            "verified": False,
        }
        _save(data)
    return token


def mark_verified(token: str) -> bool:
    with _LOCK:
        data = _prune(_load())
        record = data.get(token)
        if not record:
            _save(data)
            return False
        record["verified"] = True
        record["verified_at"] = time.time()
        _save(data)
        return True


def is_verified(token: str) -> bool:
    with _LOCK:
        data = _prune(_load())
        record = data.get(token)
        return bool(record and record.get("verified"))


def get_verified_gate(token: str):
    with _LOCK:
        data = _prune(_load())
        record = data.get(token)
        return dict(record) if record and record.get("verified") else None


def consume_gate(token: str, user_id: int):
    with _LOCK:
        data = _prune(_load())
        record = data.get(token)
        if not record or not record.get("verified") or int(record.get("user_id", 0)) != int(user_id):
            _save(data)
            return None
        data.pop(token, None)
        _save(data)
        return record.get("payload")


def take_verified_gate(token: str):
    """Atomically consume a verified gate and return its full delivery record."""
    with _LOCK:
        data = _prune(_load())
        record = data.get(token)
        if not record or not record.get("verified"):
            _save(data)
            return None
        data.pop(token, None)
        _save(data)
        return record
