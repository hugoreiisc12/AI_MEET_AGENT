"""Agendador do bot (ADR-023): envio no horário, uma vez só, e agendas do Google e do Outlook."""
from datetime import datetime, timedelta, timezone

import pytest

from infrastructure.calendar import ics_feed
from infrastructure.schedule_store import JsonScheduleStore
from test_api import ctx, signup, with_login  # noqa: F401  (fixtures)
from use_cases.bot_schedule import LATE_S, STUCK_S, BotScheduler, CalendarFeedError

URL = "https://meet.google.com/abc-defg-hij"
T = 4_000_000_000.0  # futuro


@pytest.fixture
def env(tmp_path):
    class Env:
        sent, events, fail = [], [], None

        def dispatch(self, url, title, owner_id):
            if self.fail:
                raise self.fail
            self.sent.append((title, owner_id))
            return "m1"
    e = Env()
    e.sent, e.events = [], []
    e.s = BotScheduler(JsonScheduleStore(str(tmp_path / "s.json")), e.dispatch, lambda *a: list(e.events))
    e.status = lambda owner="ana": [i["status"] for i in e.s.list(owner)]
    return e


def test_envia_no_horario_e_uma_vez(env):
    env.s.add("ana", "Daily", URL, T)
    env.s.send_due(T - 300)
    assert env.sent == [] and env.status() == ["scheduled"]
    env.s.send_due(T - 30)
    env.s.send_due(T)
    assert env.sent == [("Daily", "ana")] and env.status() == ["sent"] and env.s.list("ana")[0]["meeting_id"] == "m1"
    with pytest.raises(ValueError):
        env.s.add("ana", "Ontem", URL, 1000.0)


def test_dois_processos_nao_mandam_dois_bots(env):
    item = env.s.add("ana", "Daily", URL, T)
    env.s._send(item, T)
    env.s._send(item, T)  # o outro processo leu a mesma lista antes
    assert len(env.sent) == 1


def test_bot_fora_do_ar_tenta_ate_o_limite(env):
    env.s.add("ana", "Daily", URL, T)
    env.fail = RuntimeError("Nenhum bot está rodando")
    env.s.send_due(T)
    assert env.status() == ["scheduled"] and "Nenhum bot" in env.s.list("ana")[0]["error"]
    env.fail = None
    env.s.send_due(T + 60)
    assert env.status() == ["sent"]

    env.s.add("bia", "Perdida", URL, T)
    env.s.send_due(T + LATE_S + 1)
    assert env.status("bia") == ["missed"] and len(env.sent) == 1


def test_link_ruim_ja_gravando_e_processo_que_caiu(env):
    env.s.add("ana", "Ruim", URL, T)
    env.fail = ValueError("link inválido")
    env.s.send_due(T)
    assert env.status() == ["error"]

    env.fail = RuntimeError("já em andamento")
    env.fail.meeting_id = "m9"
    env.s.add("bia", "Dupla", URL, T)
    env.s.send_due(T)
    assert env.s.list("bia")[0]["meeting_id"] == "m9" and env.status("bia") == ["sent"]

    item = env.s.add("caio", "Caiu", URL, T)
    env.s.store.transition(item["_id"], "scheduled", status="sending", claimed_at=T)
    env.s.send_due(T + STUCK_S + 1)
    assert env.status("caio") == ["error"]


def test_agenda_remarca_remove_e_respeita_o_que_foi_desligado(env):
    import time
    now = time.time()
    ev = lambda key, start, title="Daily": {"key": key, "title": title, "meeting_url": URL, "start": start}
    env.events = [ev("a", now + 1000), ev("b", now + 2000), ev("c", now + 3000)]
    env.s.connect("ana", "google", "https://calendar.google.com/x.ics")
    a, b, c = env.s.list("ana")
    assert env.s.set_enabled(b, False)

    env.events = [ev("a", now + 5000, "Daily nova"), ev("b", now + 2000)]  # "c" apagado na agenda
    env.s.sync_feeds(now + 60)
    assert len(env.s.list("ana")) == 3  # ainda não passou o intervalo entre leituras
    env.s.sync_feeds(now + 400)
    assert [(i["title"], i["status"]) for i in env.s.list("ana")] == [("Daily", "canceled"), ("Daily nova", "scheduled")]
    env.s.disconnect("ana", "google")
    assert env.s.list("ana") == [] and env.s.store.feeds() == []


ICS = """BEGIN:VCALENDAR
VERSION:2.0
PRODID:teste
BEGIN:VTIMEZONE
TZID:E. South America Standard Time
BEGIN:STANDARD
DTSTART:16010101T000000
TZOFFSETFROM:-0300
TZOFFSETTO:-0300
END:STANDARD
END:VTIMEZONE
BEGIN:VEVENT
UID:serie
SUMMARY:Daily
DTSTART;TZID=E. South America Standard Time:20270104T090000
DTEND;TZID=E. South America Standard Time:20270104T093000
RRULE:FREQ=DAILY;COUNT=3
EXDATE;TZID=E. South America Standard Time:20270105T090000
X-GOOGLE-CONFERENCE:https://meet.google.com/abc-defg-hij
END:VEVENT
BEGIN:VEVENT
UID:unico
SUMMARY:Cliente
DTSTART:20270104T{hora}0000Z
DTEND:20270104T200000Z
DESCRIPTION:Entre em https://teams.microsoft.com/l/meetup-join/19%3ameeting_x/0?context=1 \\nObrigado
END:VEVENT
BEGIN:VEVENT
UID:sem-link
SUMMARY:Almoço
DTSTART:20270104T150000Z
DTEND:20270104T160000Z
END:VEVENT
BEGIN:VEVENT
UID:cancelado
STATUS:CANCELLED
DTSTART:20270104T150000Z
DTEND:20270104T160000Z
LOCATION:https://meet.google.com/zzz-zzzz-zzz
END:VEVENT
END:VCALENDAR
"""


def test_le_agenda_ical_com_recorrencia_e_fuso():
    start = datetime(2027, 1, 1, tzinfo=timezone.utc)
    window = start.timestamp(), (start + timedelta(days=14)).timestamp()
    events = sorted(ics_feed.parse_events(ICS.replace("{hora}", "18").encode(), *window), key=lambda e: e["start"])
    utc = [datetime.fromtimestamp(e["start"], timezone.utc).strftime("%d %H:%M") for e in events]
    assert [e["title"] for e in events] == ["Daily", "Cliente", "Daily"] and utc == ["04 12:00", "04 18:00", "06 12:00"]
    assert events[1]["meeting_url"].startswith("https://teams.microsoft.com/l/meetup-join/")
    assert len({e["key"] for e in events}) == 3
    moved = ics_feed.parse_events(ICS.replace("{hora}", "19").encode(), *window)
    assert {e["key"] for e in moved} == {e["key"] for e in events}  # remarcado continua o mesmo agendamento
    with pytest.raises(CalendarFeedError):
        ics_feed.parse_events(b"<html>login</html>", *window)


@pytest.mark.parametrize("url", [
    "http://calendar.google.com/x.ics", "https://localhost/x.ics", "https://calendar.google.com.evil.com/x.ics",
    "https://calendar.google.com:8080/x.ics", "https://a@calendar.google.com/x.ics", "file:///etc/passwd", "",
])
def test_so_abre_enderecos_das_agendas(url):
    with pytest.raises(CalendarFeedError):
        ics_feed.check_url("google", url)
    assert ics_feed.check_url("outlook", "webcal://outlook.live.com/a.ics") == "https://outlook.live.com/a.ics"


def test_redirecionamento_para_fora_e_erro_nao_vazam(monkeypatch):
    import requests

    class Res:
        is_redirect, headers = True, {"Location": "http://169.254.169.254/latest"}
        def __enter__(self): return self
        def __exit__(self, *a): return False
    monkeypatch.setattr(ics_feed.requests, "get", lambda *a, **k: Res())
    with pytest.raises(CalendarFeedError):
        ics_feed.fetch_events("google", "https://calendar.google.com/segredo.ics", 0, 1)

    def down(*a, **k):
        raise requests.ConnectionError("falhou em /segredo.ics")
    monkeypatch.setattr(ics_feed.requests, "get", down)
    with pytest.raises(CalendarFeedError) as err:
        ics_feed.fetch_events("google", "https://calendar.google.com/segredo.ics", 0, 1)
    assert "segredo" not in str(err.value)


def test_api_do_agendador(with_login):  # noqa: F811
    c = with_login.client
    ana, _ = signup(with_login)
    bia, _ = signup(with_login, email="bia@empresa.com", name="Bia")
    start = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    new = lambda **k: c.post("/schedule/", headers=ana, json={"meeting_url": URL, "start": start, **k})
    r = new()
    assert r.status_code == 201 and r.json()["title"] == "Reunião no Google Meet"
    assert new(meeting_url="https://discord.com/channels/1/2").status_code == 422
    assert new(start="2020-01-01T10:00:00Z").status_code == 422 and new(start="2099-01-01T10:00:00").status_code == 422
    path = f"/schedule/{r.json()['id']}"
    assert c.get("/schedule/", headers=bia).json() == [] and c.delete(path, headers=bia).status_code == 404
    assert c.patch(path, headers=ana, json={"enabled": False}).json()["status"] == "canceled"
    assert c.patch(path, headers=ana, json={"enabled": True}).json()["status"] == "scheduled"
    assert c.delete(path, headers=ana).status_code == 204

    with_login.container.agenda = [{"key": "k", "title": "Da agenda", "meeting_url": URL,
                                    "start": datetime.now().timestamp() + 5}]
    r = c.put("/schedule/calendars/google", headers=ana, json={"url": "https://calendar.google.com/segredo.ics"})
    assert r.status_code == 200 and "segredo" not in r.text + c.get("/schedule/calendars", headers=ana).text
    assert c.get("/schedule/calendars", headers=bia).json() == []
    item = c.get("/schedule/", headers=ana).json()[0]
    assert item["origin"] == "google" and c.delete(f"/schedule/{item['id']}", headers=ana).status_code == 409
    with_login.container.scheduler.send_due()
    assert len(with_login.container.bots) == 1  # o bot saiu, pelo mesmo caminho do botão
    done = c.get("/schedule/", headers=ana).json()[0]
    assert done["status"] == "sent" and c.get(f"/meetings/{done['meeting_id']}", headers=ana).status_code == 200
    assert c.delete("/schedule/calendars/google", headers=ana).status_code == 204
