from infrastructure.recorder.totp import totp_code

# RFC 6238, apêndice B: segredo ASCII "12345678901234567890" em base32, SHA-1.
RFC_SECRET = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"


def test_totp_bate_com_os_vetores_da_rfc_6238():
    assert totp_code(RFC_SECRET, now=59, digits=8) == "94287082"
    assert totp_code(RFC_SECRET, now=1111111109, digits=8) == "07081804"
    assert totp_code(RFC_SECRET, now=59) == "287082"


def test_totp_aceita_segredo_com_espacos_e_minusculas():
    spaced = "gezd gnbv gy3t qojq gezd gnbv gy3t qojq"
    assert totp_code(spaced, now=59) == totp_code(RFC_SECRET, now=59)


def test_totp_muda_a_cada_30_segundos():
    assert totp_code(RFC_SECRET, now=59) != totp_code(RFC_SECRET, now=60)
    assert totp_code(RFC_SECRET, now=30) == totp_code(RFC_SECRET, now=59)
