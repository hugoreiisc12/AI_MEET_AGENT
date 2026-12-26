"""Agenda do usuário pelo link iCal (.ics), que o Google Calendar e o Outlook oferecem.

Por que não OAuth: exigiria registrar um aplicativo no Google e outro na Microsoft, com aprovação
do administrador em muitas empresas. O link secreto dá a mesma leitura e cada usuário liga o seu.
O link abre a agenda inteira de quem o colou: nunca vai para log, mensagem de erro nem resposta da API.
"""
from __future__ import annotations

from datetime import datetime, timezone
from urllib.parse import urljoin, urlparse

import requests

from infrastructure.calendar.google_calendar_service import _URL, _key
from use_cases.bot_schedule import CalendarFeedError

# Só os servidores das duas agendas: o endereço vem do usuário e é o servidor que o abre.
HOSTS = {
    "google": ("calendar.google.com",),
    "outlook": ("outlook.live.com", "outlook.office365.com", "outlook.office.com"),
}
MAX_BYTES = 10 * 1024 * 1024
_TIMEOUT = (5, 20)
_LINK_FIELDS = ("X-GOOGLE-CONFERENCE", "X-MICROSOFT-SKYPETEAMSMEETINGURL", "LOCATION", "URL", "DESCRIPTION")


def check_url(provider: str, url: str) -> str:
    """O link pronto para abrir, ou CalendarFeedError com o motivo."""
    url = url.strip()
    if url.lower().startswith("webcal://"):
        url = "https://" + url[len("webcal://"):]
    parsed = urlparse(url)
    try:
        port = parsed.port
    except ValueError:
        port = -1
    if parsed.scheme != "https" or parsed.hostname not in HOSTS[provider] or port not in (None, 443) or parsed.username:
        raise CalendarFeedError(f"Este não é um link iCal do {'Google Calendar' if provider == 'google' else 'Outlook'} "
                                f"(esperado: https://{HOSTS[provider][0]}/….ics).")
    return url


def _download(provider: str, url: str) -> bytes:
    try:
        for _ in range(4):  # cada redirecionamento passa pela mesma conferência de endereço
            url = check_url(provider, url)
            with requests.get(url, timeout=_TIMEOUT, stream=True, allow_redirects=False) as res:
                if res.is_redirect:
                    url = urljoin(url, res.headers["Location"])
                    continue
                if res.status_code != 200:
                    raise CalendarFeedError(f"A agenda recusou o link (erro {res.status_code}). Gere um link novo e cole aqui.")
                body = b""
                for block in res.iter_content(65536):
                    body += block
                    if len(body) > MAX_BYTES:
                        raise CalendarFeedError("Agenda grande demais (limite de 10 MB).")
                return body
    except requests.RequestException:  # sem o texto da exceção: ele traz o link secreto
        raise CalendarFeedError("Não foi possível falar com o servidor da agenda.") from None
    raise CalendarFeedError("O link da agenda redireciona vezes demais.")


def parse_events(body: bytes, start: float, end: float) -> list[dict]:
    """Eventos com link de reunião entre `start` e `end`, com as recorrências abertas:
    {"key", "title", "meeting_url", "start"}. `key` não muda quando o evento é remarcado."""
    import icalendar  # só aqui: o worker do bot no host não precisa destas bibliotecas
    import recurring_ical_events
    if b"BEGIN:VCALENDAR" not in body[:2000]:
        raise CalendarFeedError("O link não devolveu uma agenda. Confira se copiou o endereço no formato iCal (.ics).")
    try:
        calendar = icalendar.Calendar.from_ical(body)
        found = recurring_ical_events.of(calendar, skip_bad_series=True).between(
            datetime.fromtimestamp(start, timezone.utc), datetime.fromtimestamp(end, timezone.utc))
        recurring = {str(e.get("UID")) for e in calendar.walk("VEVENT") if e.get("RRULE") or e.get("RDATE")}
    except Exception as exc:
        raise CalendarFeedError(f"A agenda veio num formato que não consegui ler ({type(exc).__name__}).") from None
    events = []
    for ev in found:
        when = ev["DTSTART"].dt
        url = _link(ev)
        if not isinstance(when, datetime) or not url or str(ev.get("STATUS", "")).upper() == "CANCELLED":
            continue  # dia inteiro, sem link de reunião ou cancelado
        uid = str(ev.get("UID", ""))
        original = ev.get("RECURRENCE-ID") if uid in recurring else None
        events.append({"key": f"{uid}|{_ts(original.dt) if original else ''}",
                       "title": str(ev.get("SUMMARY") or "Reunião da agenda")[:200], "meeting_url": url,
                       "start": _ts(when)})
    return events


def _ts(value) -> float:
    if not isinstance(value, datetime):
        value = datetime(value.year, value.month, value.day)
    return value.timestamp()  # sem fuso no arquivo = hora local do servidor (TZ do compose)


def _link(event) -> str:
    for name in _LINK_FIELDS:
        for url in _URL.findall(str(event.get(name) or "")):
            if _key(url):
                return url
    return ""


def fetch_events(provider: str, url: str, start: float, end: float) -> list[dict]:
    return parse_events(_download(provider, url), start, end)
