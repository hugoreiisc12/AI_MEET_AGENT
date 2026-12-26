"""Agendador do bot (ADR-023): no horário, o bot entra sozinho na reunião.

Um agendamento vem de duas origens: o usuário marcou à mão ou a agenda dele (Google Calendar,
Outlook) tem um evento com link de reunião. `send_due` e `sync_feeds` rodam a cada poucos segundos na API.

Estados: scheduled → sending → sent (bot enviado) | missed (o horário passou) | error.
`canceled` = o usuário desligou um evento da agenda: a sincronização não o liga de novo.
Horários em segundos desde 1970 (UTC): sem fuso para confundir entre Mongo, JSON e containers.
"""
from __future__ import annotations

import hashlib
import logging
import time
import uuid
from typing import Callable, Optional

logger = logging.getLogger(__name__)

EARLY_S = 60           # o bot sai um minuto antes: precisa abrir o navegador e pedir para entrar
LATE_S = 10 * 60       # até quando ainda vale entrar atrasado (bot fora do ar, sistema reiniciando)
SYNC_EVERY_S = 5 * 60
SYNC_WINDOW_S = 14 * 86400
STUCK_S = 5 * 60       # "sending" há mais que isso: o processo caiu no meio do envio
KEEP_S = 30 * 86400
PROVIDERS = ("google", "outlook")


class CalendarFeedError(Exception):
    """Agenda que não deu para ler; a mensagem pode ser mostrada ao usuário."""


class BotScheduler:
    def __init__(self, store, dispatch: Callable[..., str], fetch_events: Callable[[str, str, float, float], list[dict]]):
        self.store, self._dispatch, self._fetch = store, dispatch, fetch_events

    # ── Agendamentos do usuário ───────────────────────────────────────

    def add(self, owner_id: str, title: str, meeting_url: str, start: float) -> dict:
        """Agendamento à mão. O link já vem validado pela rota."""
        if start < time.time() - EARLY_S:
            raise ValueError("Escolha um horário no futuro.")
        item = _item(uuid.uuid4().hex, owner_id, "manual", title, meeting_url, start)
        self.store.add(item)
        return item

    def list(self, owner_id: str) -> list[dict]:
        return sorted(self.store.items(owner_id), key=lambda i: i["start"])

    def set_enabled(self, item: dict, enabled: bool) -> bool:
        if enabled and item["start"] < time.time() - LATE_S:
            raise ValueError("O horário desta reunião já passou.")
        return self.store.transition(item["_id"], "canceled" if enabled else "scheduled",
                                     status="scheduled" if enabled else "canceled", error="")

    # ── Agendas externas ──────────────────────────────────────────────

    def connect(self, owner_id: str, provider: str, url: str) -> dict:
        """Liga a agenda e já sincroniza. CalendarFeedError se o link não puder ser lido: nada é gravado."""
        now = time.time()
        events = self._fetch(provider, url, now - LATE_S, now + SYNC_WINDOW_S)
        feed = {"_id": f"{owner_id}:{provider}", "owner_id": owner_id, "provider": provider, "url": url,
                "last_sync": now, "error": ""}
        self.store.put_feed(feed)
        self._merge(feed, events, now)
        return feed

    def disconnect(self, owner_id: str, provider: str) -> None:
        self.store.delete_feed(f"{owner_id}:{provider}")
        for item in self.store.items(owner_id):
            if item["origin"] == provider and item["status"] in ("scheduled", "canceled"):
                self.store.delete(item["_id"])

    def sync(self, feed: dict, now: Optional[float] = None) -> None:
        now = now or time.time()
        try:
            events = self._fetch(feed["provider"], feed["url"], now - LATE_S, now + SYNC_WINDOW_S)
        except CalendarFeedError as exc:  # os agendamentos já trazidos continuam valendo
            self.store.set_feed(feed["_id"], error=str(exc), last_sync=now)
            return
        if not any(f["_id"] == feed["_id"] for f in self.store.feeds()):
            return  # desligada durante a leitura: não traz os agendamentos de volta
        self._merge(feed, events, now)
        self.store.set_feed(feed["_id"], error="", last_sync=now)

    def _merge(self, feed: dict, events: list[dict], now: float) -> None:
        owner, provider = feed["owner_id"], feed["provider"]
        known = {i["_id"]: i for i in self.store.items(owner) if i["origin"] == provider}
        seen = set()
        for ev in events:
            item_id = hashlib.sha256(f"{owner}|{provider}|{ev['key']}".encode()).hexdigest()[:32]
            seen.add(item_id)
            old = known.get(item_id)
            new = {"title": ev["title"], "meeting_url": ev["meeting_url"], "start": ev["start"]}
            if old is None:
                if ev["start"] >= now - LATE_S:
                    self.store.add(_item(item_id, owner, provider, **new))
            elif any(old[k] != v for k, v in new.items()):
                if old["status"] in ("scheduled", "canceled"):
                    self.store.transition(item_id, old["status"], **new)
                elif old["status"] != "sending" and ev["start"] > max(now, old["start"]):
                    self.store.transition(item_id, old["status"], status="scheduled", error="", **new)  # remarcada
        for item in known.values():  # sumiu da agenda (cancelada ou apagada lá): não entra mais
            if item["_id"] not in seen and item["status"] == "scheduled" and item["start"] > now:
                self.store.delete(item["_id"])

    # ── Laços (separados: uma agenda lenta não pode atrasar a entrada do bot) ──

    def sync_feeds(self, now: Optional[float] = None) -> None:
        now = now or time.time()
        for feed in self.store.feeds():
            # Um processo só por vez: quem marca last_sync primeiro é quem sincroniza.
            if self.store.claim_sync(feed["_id"], now, before=now - SYNC_EVERY_S):
                try:
                    self.sync(feed, now)
                except Exception:  # a agenda de um usuário não pode parar o bot dos outros
                    logger.exception("Falha ao sincronizar a agenda %s", feed["provider"])
        self.store.purge(now - KEEP_S)

    def send_due(self, now: Optional[float] = None) -> None:
        now = now or time.time()
        for item in self.store.by_status("sending"):
            if item.get("claimed_at", 0) < now - STUCK_S:
                self.store.transition(item["_id"], "sending", status="error",
                                      error="O envio do bot foi interrompido. Mande o bot pelo Estúdio.")
        for item in self.store.by_status("scheduled"):
            if item["start"] <= now + EARLY_S:
                self._send(item, now)

    def _send(self, item: dict, now: float) -> None:
        if item["start"] < now - LATE_S:
            self.store.transition(item["_id"], "scheduled", status="missed",
                                  error=item.get("error") or "O horário passou com o Meet Agent desligado.")
            return
        if not self.store.transition(item["_id"], "scheduled", status="sending", claimed_at=now):
            return  # outro processo pegou, ou o usuário cancelou agora
        try:
            meeting_id = self._dispatch(item["meeting_url"], item["title"], owner_id=item["owner_id"])
        except ValueError as exc:  # link que não serve: tentar de novo não resolve
            self.store.transition(item["_id"], "sending", status="error", error=str(exc))
            return
        except Exception as exc:
            meeting_id = getattr(exc, "meeting_id", "")  # MeetingInProgress: o bot já está nesta reunião
            if not meeting_id:  # bot fora do ar ou sem credencial: tenta de novo até LATE_S
                logger.warning("Agendamento %s não enviado: %s", item["_id"], exc)
                self.store.transition(item["_id"], "sending", status="scheduled", error=str(exc)[:300])
                return
        self.store.transition(item["_id"], "sending", status="sent", meeting_id=meeting_id, error="")
        logger.info("[%s] bot enviado pelo agendador", meeting_id)


def _item(item_id: str, owner_id: str, origin: str, title: str, meeting_url: str, start: float) -> dict:
    return {"_id": item_id, "owner_id": owner_id, "origin": origin, "title": title, "meeting_url": meeting_url,
            "start": start, "status": "scheduled", "error": "", "meeting_id": ""}
