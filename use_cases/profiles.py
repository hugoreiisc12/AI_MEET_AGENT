"""Perfil profissional de participantes (§22 do contrato): o sistema junta as evidências, o modelo escreve.

O modelo local conta mal e mistura pessoas quando recebe várias transcrições. Aqui saem prontos, por
pessoa: presença, falas, perguntas, tarefas, contribuições e o que ela mesma disse sobre o próprio
papel, cada item com a reunião de origem.

ponytail: a mesma pessoa = mesmo nome (ou só o primeiro nome igual). Homônimos se misturam; o bloco
avisa. Identidade certa exigiria o e-mail do participante, que o Meet não entrega ao bot.
"""
from __future__ import annotations

import re

from domain.entities.meeting import Meeting
from use_cases.meeting_index import _norm

MAX_PEOPLE = 6
_LINE = re.compile(r"^\[(\d{1,2}:\d{2}(?::\d{2})?)\]\s*([^:\]\n]{1,60}):\s*(.+)$", re.MULTILINE)
_ABOUT_SELF = re.compile(r"\b(eu sou|sou (o|a|respons[áa]vel|d[aoe]|gerente|analista|dev|l[íi]der)|me chamo|meu nome|"
                         r"trabalho (com|na|no|como)|atuo|minha (área|equipe|função|experiência|formação)|"
                         r"meu (papel|time|cargo)|cuido d|sou eu (que|quem)|tenho experiência)", re.IGNORECASE)


def _same(a: str, b: str) -> bool:
    """"Ana" e "Ana Souza" são a mesma; "Ana Souza" e "Ana Lima", não."""
    x, y = _norm(a).split(), _norm(b).split()
    n = min(len(x), len(y))
    return n > 0 and x[:n] == y[:n]


def people(meeting: Meeting) -> list[str]:
    """Nomes que aparecem na reunião, de quem mais falou para quem menos falou."""
    counts: dict[str, int] = {}
    for _, name, _ in _LINE.findall(meeting.transcript_formatted or ""):
        counts[name.strip()] = counts.get(name.strip(), 0) + 1
    names = sorted(counts, key=lambda n: -counts[n]) + list(meeting.participants)
    if meeting.summary:
        names += [t.responsible for t in meeting.summary.tasks if _norm(t.responsible) != "nao definido"]
    return list(dict.fromkeys(n for n in names if n))


def _asked(question: str, names: list[str]) -> list[str]:
    words = _norm(question).split()
    return [n for n in names if _norm(n) and _norm(n).split()[0] in words]


def profile_block(question: str, meeting: Meeting, others: list[Meeting], max_chars: int) -> str:
    """Evidências das pessoas citadas na pergunta; sem nome citado, das que mais falaram na reunião aberta."""
    history = [meeting, *sorted(others, key=lambda m: m.started_at, reverse=True)]
    names = _asked(question, list(dict.fromkeys(n for m in history for n in people(m)))) or people(meeting)
    chosen: list[str] = []
    for name in names:
        if not any(_same(name, c) for c in chosen):
            chosen.append(name)
    chosen = chosen[:MAX_PEOPLE]
    if not chosen:
        return ""
    share = max_chars // len(chosen)
    body = "\n\n".join(_person(name, meeting, history, share) for name in chosen)
    return ("EVIDÊNCIAS PARA O PERFIL (§22), reunidas e contadas pelo sistema em "
            f"{len(history)} reunião(ões) a que o usuário tem acesso. Use só isto e a transcrição; não conte de novo. "
            f"Nomes iguais podem ser de pessoas diferentes:\n{body}\n\n")


def _person(name: str, opened: Meeting, history: list[Meeting], max_chars: int) -> str:
    present, speeches, questions = [], 0, 0
    tasks, points, about = [], [], []
    for m in history:
        lines = [(ts, who, text) for ts, who, text in _LINE.findall(m.transcript_formatted or "") if _same(who, name)]
        speeches += len(lines)
        questions += sum("?" in text for _, _, text in lines)
        if lines or any(_same(p, name) for p in m.participants):
            present.append(m)
        origin = f"{m.title} · {m.started_at:%d/%m/%Y}"
        for ts, who, text in lines:
            if _ABOUT_SELF.search(text):  # no formato de citação do §20, para a verificação poder conferir
                about.append(f"[{ts}] {who}: {text[:240]}" if m is opened else f"[{origin} · {ts}] {who}: {text[:240]}")
        if m.summary:
            tasks += [f"- [{origin}] tarefa {'concluída' if t.done else 'aberta'}: {t.description}"
                      for t in m.summary.tasks if _same(t.responsible, name)]
            points += [f"- [{origin}] contribuição: {p}"
                       for c in m.summary.contributions if _same(c.get("speaker", ""), name) for p in c.get("points", [])]
    done = sum("tarefa concluída" in t for t in tasks)
    head = [f"### {name}",
            f"- presente em {len(present)} de {len(history)} reunião(ões); {speeches} fala(s), {questions} com pergunta",
            f"- tarefas atribuídas: {len(tasks)} ({done} concluída(s), {len(tasks) - done} aberta(s))"]
    size, kept = sum(map(len, head)), []
    for line in ([*(["Falas em que descreve o próprio papel (literais):"] if about else []), *about[:5], *points, *tasks]):
        if size + len(line) > max_chars:
            break
        kept.append(line)
        size += len(line) + 1
    return "\n".join([*head, *kept])
