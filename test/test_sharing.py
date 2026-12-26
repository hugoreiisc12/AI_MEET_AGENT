"""Compartilhamento (ADR-023): o convidado lê e pergunta; não altera e não alcança o resto do dono."""
import pytest

from domain.entities.meeting import Meeting, MeetingStatus, Summary, Task
from test_api import ctx, signup, with_login  # noqa: F401  (fixtures)
from use_cases.chat_with_meeting import ChatWithMeetingInput, ChatWithMeetingUC


@pytest.fixture
def shared(with_login):  # noqa: F811
    c = with_login.client
    signup(with_login, email="admin@x.com", name="Admin")
    with_login.ana, ana = signup(with_login, email="ana@x.com", name="Ana")
    with_login.bia, bia = signup(with_login, email="bia@x.com", name="Bia")
    with_login.ana_id, with_login.bia_id = ana["id"], bia["id"]
    with_login.repo.save(Meeting(id="m1", title="Daily", owner_id=ana["id"], transcript_text="Ana: oi",
                                 status=MeetingStatus.DONE, summary=Summary(tasks=[Task("Revisar")])))
    with_login.repo.save(Meeting(id="m2", title="Segredo", owner_id=ana["id"], transcript_text="Ana: demissões",
                                 status=MeetingStatus.DONE))
    assert c.get("/meetings/m1", headers=with_login.bia).status_code == 404
    r = c.post("/meetings/m1/share", headers=with_login.ana, json={"email": "BIA@x.com"})
    assert r.status_code == 201 and r.json()["name"] == "Bia"
    return with_login


def test_convidado_le_mas_nao_altera(shared):
    c, bia, ana = shared.client, shared.bia, shared.ana
    assert [(m["meeting_id"], m["access"], m["owner_name"]) for m in c.get("/meetings/", headers=bia).json()] == \
        [("m1", "shared", "Ana")]
    assert c.get("/meetings/m1", headers=bia).status_code == 200 and c.get("/meetings/m2", headers=bia).status_code == 404
    for method, path, body in [
        ("delete", "/meetings/m1", None), ("post", "/meetings/m1/process", None), ("post", "/meetings/m1/resume", None),
        ("patch", "/meetings/m1/tasks/0", {"done": True}), ("delete", "/meetings/m1/chat", None),
        ("post", "/meetings/m1/share", {"email": "admin@x.com"}), ("get", "/meetings/m1/share", None),
        ("delete", f"/meetings/m1/share/{shared.ana_id}", None),
    ]:
        assert c.request(method, path, headers=bia, json=body).status_code == 403, path
    assert [g["email"] for g in c.get("/meetings/m1/share", headers=ana).json()] == ["bia@x.com"]
    # o worker que salva uma cópia antiga não desfaz o convite, nem devolve o acesso de quem saiu
    old = shared.repo.find_by_id("m1")
    assert c.delete(f"/meetings/m1/share/{shared.bia_id}", headers=bia).status_code == 204  # sai sozinha
    shared.repo.save(old)
    assert c.get("/meetings/m1", headers=bia).status_code == 404


def test_convite_exige_conta(shared):
    share = lambda email: shared.client.post("/meetings/m1/share", headers=shared.ana, json={"email": email}).status_code
    assert share("ninguem@x.com") == 404 and share("ana@x.com") == 409


def test_convidado_so_confirma_o_proprio_email(shared):
    shared.repo.append_chat("m1", [{"role": "assistant", "content": "", "action": {
        "id": "a1", "type": "email", "status": "pending", "to": ["z@x.com"], "author_id": shared.ana_id}}])
    cancel = lambda who: shared.client.post("/meetings/m1/actions/a1/cancel", headers=who).status_code
    assert cancel(shared.bia) == 403 and cancel(shared.ana) == 200


class _Memory:
    def list(self, owner):
        return [{"text": f"nota de {owner}"}]


def _seen(repo, **asker):
    seen = {}

    class LLM:
        def chat(self, question, context, history, question_context="", **_):
            seen["text"] = context + question_context
            return "ok"
    uc = ChatWithMeetingUC(LLM(), repository=repo, memory_store=_Memory())
    question = asker.pop("question", "O que ficou em aberto?")
    uc.execute(ChatWithMeetingInput(meeting=repo.find_by_id("aberta"), question=question, **asker))
    return seen["text"]


def test_agente_nao_leva_ao_convidado_as_outras_reunioes_do_dono(tmp_path):
    from infrastructure.json_meeting_repository import JsonMeetingRepository
    repo = JsonMeetingRepository(str(tmp_path))
    done = dict(transcript_text="Ana: oi", transcript_formatted="[00:00] Ana: oi", status=MeetingStatus.DONE)
    repo.save(Meeting(id="aberta", title="Aberta", owner_id="ana", **done))
    repo.save(Meeting(id="x", title="Do dono", owner_id="ana", summary=Summary(tasks=[Task("Demitir Caio", "Ana")]), **done))
    repo.save(Meeting(id="y", title="Da convidada", owner_id="bia", summary=Summary(tasks=[Task("Comprar bolo", "Ana")]), **done))
    antes = _seen(repo)
    assert "Demitir Caio" in antes and "nota de ana" in antes

    repo.set_share("aberta", "bia", True)
    for question in ("O que ficou em aberto?", "O que mudou nas outras reuniões?", "Trace o perfil da Ana"):
        text = _seen(repo, asker_id="bia", asker_name="Bia", question=question)
        assert "Demitir Caio" not in text and "nota de ana" not in text and "Do dono" not in text, question
    # na conversa lida por convidados, outra reunião só entra quando quem pergunta pede
    assert "Demitir Caio" not in _seen(repo)
    assert "Demitir Caio" in _seen(repo, question="O que mudou desde a reunião anterior?")
    # o administrador alcança o histórico do dono, com as próprias notas
    repo.set_share("aberta", "bia", False)
    admin = _seen(repo, asker_id="adm", asker_name="Adm", sees_all=True)
    assert "Demitir Caio" in admin and "nota de adm" in admin
    assert repo.find_by_id("aberta").chat_history[-2]["author"] == "Adm"


def test_perfil_junta_evidencias_do_historico(tmp_path):
    from datetime import datetime
    from use_cases.chat_with_meeting import classify_intent
    from use_cases.contract_checks import check_answer
    from use_cases.profiles import profile_block
    m1 = Meeting(id="1", title="Kickoff", started_at=datetime(2026, 12, 1), participants=["Ana Souza", "Caio"],
                 transcript_formatted="[00:01] Ana Souza: Sou a líder de dados da empresa.\n[00:02] Caio: Qual o prazo?")
    m2 = Meeting(id="2", title="Daily", started_at=datetime(2026, 12, 8), participants=["Ana Lima", "Ana Souza"],
                 transcript_formatted="[00:03] Ana Souza: Feito.",
                 summary=Summary(tasks=[Task("Migrar tabela", "Ana Souza", done=True), Task("Outra", "Ana Lima")],
                                 contributions=[{"speaker": "Ana Souza", "points": ["Propôs migrar em fases"]}]))
    assert classify_intent("Trace o perfil da Ana Souza") == "perfil"
    block = profile_block("Trace o perfil do Caio", m2, [m1], 4000)
    assert "### Caio" in block and "### Ana" not in block and "1 fala(s), 1 com pergunta" in block
    block = profile_block("Trace o perfil da Ana Souza", m2, [m1], 4000)
    souza = block.split("### Ana Souza")[1].split("###")[0]
    assert "presente em 2 de 2" in souza and "tarefas atribuídas: 1 (1 concluída(s)" in souza
    quote = "[Kickoff · 01/12/2026 · 00:01] Ana Souza: Sou a líder de dados da empresa."
    assert quote in souza and "Propôs migrar em fases" in souza and "Outra" not in souza
    assert check_answer(f"Ela lidera a área de dados. {quote}", block, "Trace o perfil") == []


def test_conhecimento_geral_separado_nao_e_contradicao():
    from use_cases.contract_checks import contradicts_itself
    start = "Isso não foi mencionado durante a reunião.\n\n"
    assert not contradicts_itself(start + "**Conhecimento geral:** OKR é um método de metas com resultados mensuráveis.")
    assert contradicts_itself(start + "Mas a equipe decidiu usar OKR a partir do próximo trimestre.")
