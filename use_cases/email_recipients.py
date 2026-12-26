"""Destinatários de e-mail tirados do que o usuário escreveu.

O modelo não decide quem recebe. Ele também não é confiável para copiar a lista: com vários
endereços no pedido, o modelo local preenchia só o primeiro e os outros sumiam sem aviso.
"""
from __future__ import annotations

import re

_EMAIL = re.compile(r"[^@\s,;:<>()\[\]\"'“”]+@[^@\s,;:<>()\[\]\"'“”]+\.[^@\s,;:<>()\[\]\"'“”]+")
_CC = re.compile(r"\b(?:cc|cco|c/c|(?:em |com )?c[óo]pia)\b(?:\s+para\b)?", re.IGNORECASE)
_TO = re.compile(r"\b(?:para|to|destinat[áa]rios?)\b", re.IGNORECASE)
# "mande para eles também": sem endereço no pedido, vale a lista escrita por último.
_SAME_PEOPLE = re.compile(r"\b(eles|elas|todos|todas|mesm[oa]s|pessoal|equipe|time|destinat[áa]rios)\b", re.IGNORECASE)


def find_emails(text: str) -> list[str]:
    """Endereços do texto, em minúsculas, em ordem e sem repetir."""
    return list(dict.fromkeys(raw.rstrip(".!?*_").lower() for raw in _EMAIL.findall(text or "")))


def split_to_cc(text: str) -> tuple[list[str], list[str]]:
    """(para, cc): o endereço vai para a cópia quando a última indicação antes dele é "cc"/"cópia"."""
    to, cc = [], []
    for address in find_emails(text):
        before = text[:text.lower().index(address)]
        last_cc = max((m.end() for m in _CC.finditer(before)), default=-1)
        last_to = max((m.end() for m in _TO.finditer(before)), default=-1)
        (cc if last_cc >= last_to and last_cc >= 0 else to).append(address)
    return (to, cc) if to else (cc, [])  # só cópia não existe: vira destinatário


def recipients(model_to: list[str], model_cc: list[str], user_texts: list[str]) -> tuple[list[str], list[str]]:
    """(para, cc) do e-mail. `user_texts`: o pedido atual e depois as mensagens antigas do usuário.
    ([], []) = falta endereço, ou o modelo pôs um que o usuário nunca escreveu."""
    typed = {a for text in user_texts for a in find_emails(text)}
    asked = [a for item in [*model_to, *model_cc] for a in find_emails(str(item))]
    if any(a not in typed for a in asked):
        return [], []
    question = user_texts[0]
    if find_emails(question):
        return split_to_cc(question)
    if _SAME_PEOPLE.search(question):
        last = next((t for t in reversed(user_texts[1:]) if find_emails(t)), "")
        if last:
            return split_to_cc(last)
    to = [a for item in model_to for a in find_emails(str(item))]
    cc = [a for item in model_cc for a in find_emails(str(item))]
    to = list(dict.fromkeys(to or cc))
    return to, [a for a in dict.fromkeys(cc) if a not in to]
