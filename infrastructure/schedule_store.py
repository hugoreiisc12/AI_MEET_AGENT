"""Agendamentos do bot e agendas ligadas (ADR-023): Mongo em collab, JSON em solo.

`transition` é a trava do agendador: só muda o estado se ele ainda for o esperado, numa operação
atômica. Com vários processos da API, só um consegue passar de scheduled para sending.
"""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path


class MongoScheduleStore:
    def __init__(self, uri: str, db_name: str) -> None:
        from pymongo import MongoClient
        db = MongoClient(uri, serverSelectionTimeoutMS=3000)[db_name]
        self._items, self._feeds = db["schedules"], db["calendar_feeds"]
        self._indexed = False

    def add(self, item: dict) -> None:
        if not self._indexed:
            self._items.create_index("owner_id")
            self._items.create_index([("status", 1), ("start", 1)])
            self._indexed = True
        # Dois processos sincronizando a mesma agenda: o segundo não sobrescreve.
        self._items.update_one({"_id": item["_id"]}, {"$setOnInsert": item}, upsert=True)

    def items(self, owner_id: str) -> list[dict]:
        return list(self._items.find({"owner_id": owner_id}))

    def by_status(self, status: str) -> list[dict]:
        return list(self._items.find({"status": status}).sort("start", 1))

    def transition(self, item_id: str, expected: str, **fields) -> bool:
        return self._items.update_one({"_id": item_id, "status": expected}, {"$set": fields}).matched_count == 1

    def delete(self, item_id: str) -> None:
        self._items.delete_one({"_id": item_id})

    def purge(self, before: float) -> None:
        self._items.delete_many({"start": {"$lt": before}})

    def feeds(self) -> list[dict]:
        return list(self._feeds.find())

    def put_feed(self, feed: dict) -> None:
        self._feeds.replace_one({"_id": feed["_id"]}, feed, upsert=True)

    def set_feed(self, feed_id: str, **fields) -> None:
        self._feeds.update_one({"_id": feed_id}, {"$set": fields})

    def claim_sync(self, feed_id: str, now: float, before: float) -> bool:
        return self._feeds.update_one({"_id": feed_id, "last_sync": {"$lt": before}},
                                      {"$set": {"last_sync": now}}).matched_count == 1

    def delete_feed(self, feed_id: str) -> None:
        self._feeds.delete_one({"_id": feed_id})


class JsonScheduleStore:
    """ponytail: arquivo inteiro relido e regravado, com trava de processo (como o JsonAuthStore);
    no solo a API roda num processo só. Com vários processos, usar o Mongo."""

    def __init__(self, path: str) -> None:
        self._path = Path(path)
        self._lock = threading.RLock()

    def _read(self) -> dict:
        if not self._path.exists():
            return {"items": {}, "feeds": {}}
        return json.loads(self._path.read_text(encoding="utf-8"))

    def _write(self, data: dict) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self._path)

    def add(self, item: dict) -> None:
        with self._lock:
            data = self._read()
            data["items"].setdefault(item["_id"], item)
            self._write(data)

    def items(self, owner_id: str) -> list[dict]:
        with self._lock:
            return [i for i in self._read()["items"].values() if i["owner_id"] == owner_id]

    def by_status(self, status: str) -> list[dict]:
        with self._lock:
            return sorted((i for i in self._read()["items"].values() if i["status"] == status),
                          key=lambda i: i["start"])

    def transition(self, item_id: str, expected: str, **fields) -> bool:
        with self._lock:
            data = self._read()
            item = data["items"].get(item_id)
            if item is None or item["status"] != expected:
                return False
            item.update(fields)
            self._write(data)
            return True

    def delete(self, item_id: str) -> None:
        with self._lock:
            data = self._read()
            if data["items"].pop(item_id, None):
                self._write(data)

    def purge(self, before: float) -> None:
        with self._lock:
            data = self._read()
            kept = {k: i for k, i in data["items"].items() if i["start"] >= before}
            if len(kept) < len(data["items"]):
                self._write({**data, "items": kept})

    def feeds(self) -> list[dict]:
        with self._lock:
            return list(self._read()["feeds"].values())

    def put_feed(self, feed: dict) -> None:
        with self._lock:
            data = self._read()
            data["feeds"][feed["_id"]] = feed
            self._write(data)

    def set_feed(self, feed_id: str, **fields) -> None:
        with self._lock:
            data = self._read()
            if feed_id in data["feeds"]:
                data["feeds"][feed_id].update(fields)
                self._write(data)

    def claim_sync(self, feed_id: str, now: float, before: float) -> bool:
        with self._lock:
            feed = self._read()["feeds"].get(feed_id)
            if feed is None or feed["last_sync"] >= before:
                return False
            self.set_feed(feed_id, last_sync=now)
            return True

    def delete_feed(self, feed_id: str) -> None:
        with self._lock:
            data = self._read()
            if data["feeds"].pop(feed_id, None):
                self._write(data)
