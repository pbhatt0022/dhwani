"""Append-only JSONL event log — survives dashboard/server restarts (plan section 10)."""
import json
import threading
from pathlib import Path

PATH = Path(__file__).resolve().parent / "events.jsonl"
_lock = threading.Lock()


def append(event):
    with _lock, PATH.open("a", encoding="utf-8") as f:
        f.write(json.dumps(event) + "\n")


def tail(n=50):
    if not PATH.exists():
        return []
    with _lock, PATH.open(encoding="utf-8") as f:
        return [json.loads(line) for line in f.readlines()[-n:]]


def clear():
    with _lock:
        PATH.unlink(missing_ok=True)
