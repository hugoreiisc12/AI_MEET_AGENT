"""Agendador do bot (ADR-023): cada usuário marca reuniões ou liga a própria agenda."""
from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import AwareDatetime, BaseModel, Field

from api.security import Principal, current_user, rate_limited
from infrastructure.recorder.platforms import detect_platform
from presentation.container import get_container
from use_cases.bot_schedule import CalendarFeedError

router = APIRouter()
Provider = Literal["google", "outlook"]
_NOT_FOUND = {404: {"description": "Agendamento não existe ou é de outro usuário"}}


class ScheduleSchema(BaseModel):
    id: str
    title: str
    meeting_url: str
    start: datetime
    origin: Literal["manual", "google", "outlook"]
    status: Literal["scheduled", "sending", "sent", "missed", "error", "canceled"] = Field(
        description="scheduled: o bot entra no horário. sent: enviado (ver meeting_id). missed: o horário passou. "
                    "canceled: desligado por você")
    error: str = ""
    meeting_id: str = ""


class NewSchedule(BaseModel):
    title: str = Field("", max_length=200)
    meeting_url: str = Field(max_length=2000)
    start: AwareDatetime = Field(description="Com fuso, ex.: 2027-01-05T14:00:00-03:00")


class EnabledRequest(BaseModel):
    enabled: bool


class CalendarLink(BaseModel):
    url: str = Field(max_length=2000, description="Link iCal (.ics) secreto da agenda")


class CalendarSchema(BaseModel):
    """O link não volta: ele abre a agenda inteira."""
    provider: Provider
    last_sync: datetime
    error: str = ""


def _scheduler():
    return get_container().scheduler


def _schema(i: dict) -> ScheduleSchema:
    return ScheduleSchema(id=i["_id"], title=i["title"], meeting_url=i["meeting_url"], origin=i["origin"],
                          start=datetime.fromtimestamp(i["start"], timezone.utc), status=i["status"],
                          error=i["error"], meeting_id=i["meeting_id"])


def _feed_schema(f: dict) -> CalendarSchema:
    return CalendarSchema(provider=f["provider"], error=f["error"],
                          last_sync=datetime.fromtimestamp(f["last_sync"], timezone.utc))


def _mine(item_id: str, principal: Principal) -> dict:
    item = next((i for i in _scheduler().list(principal.owner_id) if i["_id"] == item_id), None)
    if item is None:
        raise HTTPException(404, "Agendamento não encontrado")
    return item


@router.get("/", response_model=list[ScheduleSchema], summary="Seus agendamentos")
def list_schedule(principal: Principal = Depends(current_user)):
    """Do mais antigo ao mais distante; os passados ficam 30 dias."""
    return [_schema(i) for i in _scheduler().list(principal.owner_id)]


@router.post("/", response_model=ScheduleSchema, status_code=201, summary="Agenda o bot para uma reunião",
             responses={422: {"description": "Link não reconhecido ou horário no passado"}})
def add_schedule(body: NewSchedule, _: Principal = Depends(rate_limited), principal: Principal = Depends(current_user)):
    """No horário, o bot pede para entrar sozinho. Precisa estar credenciado (GET /bot/status)."""
    url = body.meeting_url.strip()
    try:
        platform = detect_platform(url)
        title = body.title.strip() or f"Reunião no {platform.label}"
        return _schema(_scheduler().add(principal.owner_id, title, url, body.start.timestamp()))
    except ValueError as exc:
        raise HTTPException(422, str(exc))


@router.patch("/{item_id}", response_model=ScheduleSchema, summary="Liga ou desliga a entrada do bot",
              responses={**_NOT_FOUND, 409: {"description": "O bot já foi enviado ou o horário passou"}})
def set_enabled(item_id: str, body: EnabledRequest, principal: Principal = Depends(current_user)):
    try:
        changed = _scheduler().set_enabled(_mine(item_id, principal), body.enabled)
    except ValueError as exc:
        raise HTTPException(409, str(exc))
    if not changed:
        raise HTTPException(409, "Este agendamento já mudou de estado. Atualize a página.")
    return _schema(_mine(item_id, principal))


@router.delete("/{item_id}", status_code=204, summary="Apaga um agendamento feito à mão",
               responses={**_NOT_FOUND, 409: {"description": "Evento da agenda: desligue em vez de apagar"}})
def delete_schedule(item_id: str, principal: Principal = Depends(current_user)):
    item = _mine(item_id, principal)
    if item["origin"] != "manual" and item["status"] in ("scheduled", "canceled"):
        raise HTTPException(409, "Este evento vem da sua agenda e voltaria na próxima sincronização: desligue-o.")
    _scheduler().store.delete(item_id)


@router.get("/calendars", response_model=list[CalendarSchema], summary="Agendas ligadas")
def list_calendars(principal: Principal = Depends(current_user)):
    return [_feed_schema(f) for f in _scheduler().store.feeds() if f["owner_id"] == principal.owner_id]


@router.put("/calendars/{provider}", response_model=CalendarSchema, summary="Liga (ou sincroniza de novo) uma agenda",
            responses={422: {"description": "O link não é de uma agenda que dê para ler"}})
def connect_calendar(provider: Provider, body: CalendarLink, _: Principal = Depends(rate_limited),
                     principal: Principal = Depends(current_user)):
    """Todo evento com link de Meet, Teams ou Zoom nos próximos 14 dias vira um agendamento. A agenda é
    relida a cada 5 minutos: remarcou lá, remarca aqui."""
    try:
        return _feed_schema(_scheduler().connect(principal.owner_id, provider, body.url.strip()))
    except CalendarFeedError as exc:
        raise HTTPException(422, str(exc))


@router.delete("/calendars/{provider}", status_code=204, summary="Desliga uma agenda e os agendamentos dela")
def disconnect_calendar(provider: Provider, principal: Principal = Depends(current_user)):
    _scheduler().disconnect(principal.owner_id, provider)
