import smtplib

import pytest

from infrastructure.email import email_sender
from infrastructure.email.email_sender import EmailSender


class FakeSMTP:
    """SMTP que, como a Kinghost, só aceita AUTH depois de um EHLO posterior ao STARTTLS."""
    last = None

    def __init__(self, host, port, timeout=0):
        self.calls, self._ehlo_ok = [], False
        FakeSMTP.last = self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def starttls(self, context=None):
        self.calls.append("starttls")
        self._ehlo_ok = False

    def ehlo(self):
        self.calls.append("ehlo")
        self._ehlo_ok = True

    def auth_plain(self, challenge=None):
        return "\0user\0pass"

    def auth(self, mechanism, authobject):
        self.calls.append("auth")
        return (235, b"ok") if self._ehlo_ok else (503, b"send HELO/EHLO first")

    def sendmail(self, sender, to, message):
        self.calls.append("sendmail")


@pytest.fixture
def sender(monkeypatch):
    monkeypatch.setattr(email_sender.smtplib, "SMTP", FakeSMTP)
    instance = EmailSender()
    s = instance._settings
    monkeypatch.setattr(s, "smtp_user", "bot@example.com")
    monkeypatch.setattr(s, "smtp_password", "secret")
    monkeypatch.setattr(s, "smtp_host", "smtp.example.com")
    return instance


def test_envia_ehlo_depois_do_starttls_e_antes_do_login(sender):
    assert sender.send_alert("dest@example.com", "teste", "corpo")
    assert FakeSMTP.last.calls == ["starttls", "ehlo", "auth", "sendmail"]


def test_login_que_responde_503_nao_conta_como_autenticado(sender, monkeypatch):
    monkeypatch.setattr(FakeSMTP, "ehlo", lambda self: self.calls.append("ehlo"))  # EHLO que não vale
    with pytest.raises(RuntimeError, match="recusou o usuário e a senha"):
        sender.send_alert("dest@example.com", "teste", "corpo")
    assert "sendmail" not in FakeSMTP.last.calls
