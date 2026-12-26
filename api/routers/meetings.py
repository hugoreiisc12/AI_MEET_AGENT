import re
import uuid
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from api.schemas.meeting import (
    DecisionSchema, MeetingDetailResponse, MeetingStatusResponse, SummarySchema, TaskSchema, UploadResponse,
)
from api.security import Principal, current_principal, rate_limited
from config.settings import get_settings
from domain.entities.meeting import Meeting, MeetingStatus
from infrastructure.email.email_sender import EmailSender
from infrastructure.exporters.markdown_exporter import MarkdownExporter
from infrastructure.transcriber.live_transcript import read_partial
from presentation.container import BotNotReady, MeetingInProgress, get_container
from use_cases.email_recipients import find_emails

router = APIRouter()
_NOT_FOUND = {404: {"description": "Reunião não existe ou é de outro usuário"}}


_GUEST = {403: {"description": "Convidado só lê e pergunta: a ação é de quem gravou (ou do administrador)"}}


def _meeting(meeting_id: str, principal: Principal, manage: bool = False) -> Meeting:
    meeting = get_container().meeting_for(meeting_id, principal.scope_id)
    if meeting is None:
        raise HTTPException(404, "Reunião não encontrada")
    if manage and not principal.manages(meeting):
        raise HTTPException(403, "Só quem gravou a reunião pode fazer isso")
    return meeting


@router.get("/", response_model=list[MeetingStatusResponse], summary="Lista as reuniões do usuário")
def list_meetings(principal: Principal = Depends(current_principal)):
    """As suas e as compartilhadas com você; o administrador recebe as de todas as contas. Da mais
    recente para a mais antiga, sem resumo nem transcrição."""
    names: dict[str, str] = {}
    return [_to_response(m, principal, with_summary=False, names=names)
            for m in get_container().meetings_of(principal.scope_id)]


AUDIO_SUFFIXES = {".wav", ".mp3", ".m4a", ".webm", ".ogg", ".flac", ".mp4", ".aac"}
_BLOCK = 1024 * 1024


_TOO_MANY = {429: {"description": "Acima de RATE_LIMIT_PER_MINUTE pedidos por minuto (cabeçalho Retry-After)"}}


@router.post("/upload", response_model=UploadResponse, summary="Envia um áudio para processar", responses={
    413: {"description": "Arquivo acima de MAX_UPLOAD_MB"}, 415: {"description": "Formato não aceito"}, **_TOO_MANY,
})
def upload_meeting(
    file: UploadFile = File(...), title: str = "Reunião sem título",
    principal: Principal = Depends(rate_limited),
):
    """Recebe áudio, salva e despacha o processamento. Acompanhe por GET /meetings/{id}/status."""
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in AUDIO_SUFFIXES:
        raise HTTPException(415, f"Formato não aceito. Use um de: {', '.join(sorted(AUDIO_SUFFIXES))}")

    settings = get_settings()
    limit = settings.max_upload_mb * 1024 * 1024
    meeting_id = str(uuid.uuid4())
    audio_dir = Path(settings.audio_storage_path)
    audio_dir.mkdir(parents=True, exist_ok=True)
    audio_path = audio_dir / f"{meeting_id}{suffix}"

    # Copia em blocos: o arquivo nunca fica inteiro em memória e o teto vale
    # mesmo que o cliente minta no Content-Length.
    written = 0
    with open(audio_path, "wb") as out:
        while block := file.file.read(_BLOCK):
            written += len(block)
            if written > limit:
                out.close()
                audio_path.unlink(missing_ok=True)
                raise HTTPException(413, f"Arquivo acima do limite de {settings.max_upload_mb} MB")
            out.write(block)
    if written == 0:
        audio_path.unlink(missing_ok=True)
        raise HTTPException(422, "Arquivo vazio")

    get_container().enqueue_processing(meeting_id, str(audio_path), title, owner_id=principal.owner_id or "")
    return UploadResponse(
        meeting_id=meeting_id,
        status=MeetingStatus.PENDING,
        message="Áudio recebido. Processamento iniciado.",
    )


class SendBotRequest(BaseModel):
    meeting_url: str = Field(examples=["https://meet.google.com/abc-defg-hij"],
                             description="Link de uma das plataformas de GET /config")
    title: str = Field("", description="Vazio = título do evento na agenda (se ligada) ou a data")


@router.post("/bot", response_model=UploadResponse, summary="Manda o bot para uma reunião", responses={
    409: {"description": "Você já mandou o bot a este link e a reunião não acabou, ou o bot não foi credenciado"},
    422: {"description": "Link não reconhecido ou plataforma sem suporte"}, **_TOO_MANY,
})
def send_bot(body: SendBotRequest, principal: Principal = Depends(rate_limited)):
    """Enfileira o bot e responde na hora com o id. Quem organiza a reunião
    precisa admitir o bot quando ele pedir para entrar."""
    try:
        meeting_id = get_container().dispatch_bot(body.meeting_url, body.title, owner_id=principal.owner_id or "")
    except MeetingInProgress as exc:
        raise HTTPException(409, f"{exc} (id {exc.meeting_id})")
    except BotNotReady as exc:
        raise HTTPException(409, str(exc))
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    return UploadResponse(
        meeting_id=meeting_id, status=MeetingStatus.PENDING, message="Bot enviado para a reunião.",
    )


@router.get("/{meeting_id}", response_model=MeetingDetailResponse, responses=_NOT_FOUND,
            summary="Reunião completa: resumo, transcrição e conversa")
def get_meeting(meeting_id: str, principal: Principal = Depends(current_principal)):
    m = _meeting(meeting_id, principal)
    return MeetingDetailResponse(
        **_to_response(m, principal, with_summary=True).model_dump(),
        transcript=m.transcript_formatted or m.transcript_text,
        chat_history=m.chat_history,
        has_audio=bool(m.audio_path and Path(m.audio_path).exists()),
    )


@router.delete("/{meeting_id}", status_code=204, summary="Apaga a reunião e a gravação",
               responses={**_GUEST, **_NOT_FOUND, 409: {"description": "Reunião em andamento"}})
def delete_meeting(meeting_id: str, principal: Principal = Depends(current_principal)):
    """A gravação continua em disco se a reunião de outro usuário ainda a usa."""
    try:
        get_container().delete_meeting(_meeting(meeting_id, principal, manage=True))
    except MeetingInProgress:
        raise HTTPException(409, "Reunião em andamento: espere terminar para apagar.")


@router.post("/{meeting_id}/process", response_model=UploadResponse, summary="Reprocessa o áudio já gravado",
             responses={**_GUEST, **_NOT_FOUND, 409: {"description": "Reunião sem áudio gravado"}})
def reprocess(meeting_id: str, principal: Principal = Depends(current_principal)):
    """Refaz transcrição e resumo (após erro, ou se o bot caiu no meio)."""
    meeting = _meeting(meeting_id, principal, manage=True)
    if not meeting.audio_path or not Path(meeting.audio_path).exists():
        raise HTTPException(409, "Reunião sem áudio gravado")
    get_container().enqueue_processing(meeting_id, meeting.audio_path, meeting.title)
    return UploadResponse(
        meeting_id=meeting_id, status=MeetingStatus.PENDING, message="Reprocessamento iniciado.",
    )


@router.get("/{meeting_id}/status", response_model=MeetingStatusResponse, responses=_NOT_FOUND,
            summary="Andamento do processamento")
def get_status(meeting_id: str, principal: Principal = Depends(current_principal)):
    """Leve, para consultar a cada poucos segundos enquanto status não for `done` ou `error`."""
    meeting = _meeting(meeting_id, principal)
    response = _to_response(meeting, principal, with_summary=True)
    container = get_container()
    response.queue_position = container.queue_position(meeting)
    prog = container.progress(meeting)
    response.stage_elapsed_s, response.stage_typical_s = prog["elapsed_s"], prog["typical_s"]
    response.stalled = prog["state"] == "stalled"
    return response


class LiveSegment(BaseModel):
    start: float
    end: float
    text: str


class LiveTranscriptResponse(BaseModel):
    meeting_id: str
    status: MeetingStatus
    segments: list[LiveSegment] = Field(description="Trechos já reconhecidos; só durante transcribing")


@router.get("/{meeting_id}/live", response_model=LiveTranscriptResponse, responses=_NOT_FOUND,
            summary="Transcrição parcial em tempo real")
def get_live_transcript(meeting_id: str, principal: Principal = Depends(current_principal)):
    """Enquanto o status for `transcribing`, devolve os trechos que o Whisper local já reconheceu.
    Fora dessa etapa (ou com o Whisper da API, que não gera parcial) a lista vem vazia:
    a transcrição final sai em GET /meetings/{id}."""
    meeting = _meeting(meeting_id, principal)
    segments = []
    if meeting.status is MeetingStatus.TRANSCRIBING and meeting.audio_path:
        segments = [LiveSegment(**s) for s in read_partial(meeting.audio_path)]
    return LiveTranscriptResponse(meeting_id=meeting_id, status=meeting.status, segments=segments)


@router.post("/{meeting_id}/resume", response_model=UploadResponse, summary="Retoma uma reunião travada",
             responses={**_GUEST, **_NOT_FOUND, 409: {"description": "A reunião não está parada numa etapa"}})
def resume(meeting_id: str, principal: Principal = Depends(current_principal)):
    """Para quando /status vier com `stalled: true` (um worker morreu no meio): recomeça a etapa
    em que parou. Seguro de repetir: as etapas são idempotentes."""
    meeting = _meeting(meeting_id, principal, manage=True)
    try:
        get_container().resume(meeting)
    except ValueError as exc:
        raise HTTPException(409, str(exc))
    return UploadResponse(meeting_id=meeting_id, status=meeting.status, message="Retomada.")


class TaskDoneRequest(BaseModel):
    done: bool


@router.patch("/{meeting_id}/tasks/{index}", response_model=MeetingStatusResponse,
              responses={**_GUEST, **_NOT_FOUND}, summary="Marca ou desmarca uma tarefa")
def set_task_done(meeting_id: str, index: int, body: TaskDoneRequest,
                  principal: Principal = Depends(current_principal)):
    """`index` é a posição da tarefa em `summary.tasks`, a partir de 0."""
    _meeting(meeting_id, principal, manage=True)
    try:
        meeting = get_container().set_task_done(meeting_id, index, body.done, principal.scope_id)
    except LookupError as exc:
        raise HTTPException(404, str(exc))
    return _to_response(meeting, principal, with_summary=True)


@router.get("/{meeting_id}/export.md", response_class=PlainTextResponse, responses=_NOT_FOUND,
            summary="Reunião em Markdown")
def export_markdown(meeting_id: str, principal: Principal = Depends(current_principal)):
    meeting = _meeting(meeting_id, principal)
    return PlainTextResponse(MarkdownExporter().render(meeting), media_type="text/markdown; charset=utf-8")


class EmailTasksRequest(BaseModel):
    to: list[str] | str = Field(description="Um ou mais endereços (lista, ou texto separado por vírgula)")


class EmailTasksResponse(BaseModel):
    ok: bool
    to: str
    refused: list[str] = Field([], description="Endereços que o servidor de e-mail recusou")


@router.post("/{meeting_id}/tasks/email", response_model=EmailTasksResponse, summary="Envia as tarefas por e-mail",
             responses={**_NOT_FOUND, 409: {"description": "SMTP não configurado ou reunião sem tarefas"}})
def email_tasks(meeting_id: str, body: EmailTasksRequest, principal: Principal = Depends(current_principal)):
    meeting = _meeting(meeting_id, principal)
    typed = body.to if isinstance(body.to, str) else ",".join(body.to)
    parts = [p for p in re.split(r"[\s,;]+", typed) if p]
    invalid = [p for p in parts if find_emails(p) != [p.lower()]]
    if not parts or invalid:
        raise HTTPException(422, "E-mail inválido" + (f": {', '.join(invalid)}" if invalid else ""))
    to = find_emails(" ".join(parts))
    try:
        refused = EmailSender().send_tasks_email(to, meeting) or []
    except RuntimeError as exc:  # SMTP desligado ou reunião sem tarefas
        raise HTTPException(409, str(exc))
    return {"ok": True, "to": ", ".join(a for a in to if a not in refused), "refused": refused}


# ── Compartilhar (ADR-023) ────────────────────────────────────────────

class GuestSchema(BaseModel):
    id: str
    name: str
    email: str


class ShareRequest(BaseModel):
    email: str = Field(description="E-mail da conta de quem vai receber acesso")


@router.get("/{meeting_id}/share", response_model=list[GuestSchema], responses={**_GUEST, **_NOT_FOUND},
            summary="Quem foi convidado para esta reunião")
def list_guests(meeting_id: str, principal: Principal = Depends(current_principal)):
    meeting = _meeting(meeting_id, principal, manage=True)
    users = [get_container().auth.by_id(uid) for uid in meeting.shared_with]
    return [GuestSchema(id=u.id, name=u.name, email=u.email) for u in users if u]


@router.post("/{meeting_id}/share", response_model=GuestSchema, status_code=201, summary="Convida um usuário",
             responses={**_GUEST, 404: {"description": "Reunião não existe, ou não há conta com este e-mail"},
                        409: {"description": "A pessoa já é a dona da reunião"}, **_TOO_MANY})
def share_meeting(meeting_id: str, body: ShareRequest, principal: Principal = Depends(rate_limited)):
    """O convidado passa a ver a reunião inteira (resumo, transcrição e a conversa já feita) e a
    perguntar ao agente nela. Não vê suas outras reuniões. Os dois precisam ter conta."""
    meeting = _meeting(meeting_id, principal, manage=True)
    guest = get_container().auth.by_email(body.email)
    if guest is None:
        raise HTTPException(404, "Não há conta com este e-mail. A pessoa precisa se cadastrar primeiro.")
    if guest.id == meeting.owner_id:
        raise HTTPException(409, "Esta pessoa já é a dona da reunião")
    get_container().repository.set_share(meeting_id, guest.id, True)
    return GuestSchema(id=guest.id, name=guest.name, email=guest.email)


@router.delete("/{meeting_id}/share/{user_id}", status_code=204, responses={**_GUEST, **_NOT_FOUND},
               summary="Tira o acesso de um convidado (ou sai da reunião)")
def unshare_meeting(meeting_id: str, user_id: str, principal: Principal = Depends(current_principal)):
    _meeting(meeting_id, principal, manage=user_id != principal.owner_id)  # o convidado pode sair sozinho
    get_container().repository.set_share(meeting_id, user_id, False)


def _access(m: Meeting, principal: Principal) -> str:
    if principal.user is None or m.owner_id == principal.user.id:
        return "owner"
    return "admin" if principal.user.is_admin else "shared"


def _owner_name(m: Meeting, names: dict[str, str]) -> str:
    if m.owner_id not in names:
        user = get_container().auth.by_id(m.owner_id) if m.owner_id else None
        names[m.owner_id] = user.name if user else ""
    return names[m.owner_id]


def _to_response(m: Meeting, principal: Principal, with_summary: bool,
                 names: Optional[dict[str, str]] = None) -> MeetingStatusResponse:
    access = _access(m, principal)
    summary = None
    if with_summary and m.summary:
        summary = SummarySchema(
            overview=m.summary.overview,
            topics=m.summary.topics,
            tasks=[
                TaskSchema(description=t.description, responsible=t.responsible, deadline=t.deadline, done=t.done)
                for t in m.summary.tasks
            ],
            decisions=[
                DecisionSchema(description=d.description, context=d.context, status=d.status)
                for d in m.summary.decisions
            ],
            contributions=m.summary.contributions,
            topic_decisions=m.summary.topic_decisions,
            open_questions=m.summary.open_questions,
        )
    return MeetingStatusResponse(
        meeting_id=m.id,
        status=m.status,
        error=m.error,
        title=m.title,
        access=access,
        owner_name="" if access == "owner" else _owner_name(m, {} if names is None else names),
        is_shared=bool(m.shared_with),
        platform=m.platform,
        started_at=m.started_at,
        duration_minutes=m.duration_minutes,
        participants=m.participants,
        summary=summary,
    )
