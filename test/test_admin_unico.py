"""Administrador único (ADR-011): só a conta de `admin_email` é admin, no cadastro e a cada partida."""
from infrastructure.auth_store import JsonAuthStore
from use_cases.auth import AuthService

ADMIN = "hugoreiis12@gmail.com"


def test_cadastro_do_email_configurado_e_admin_sem_diferenciar_maiusculas(tmp_path):
    store = JsonAuthStore(str(tmp_path / "auth.json"))
    auth = AuthService(store, admin_email="HugoReiis12@Gmail.com")
    outra = auth.register("Ana", "ana@empresa.com", "senha-forte")
    dono = auth.register("Hugo", "Hugoreiis12@gmail.com", "senha-forte")
    assert store.user_by_id(dono.id).is_admin
    assert not store.user_by_id(outra.id).is_admin


def test_sem_email_configurado_ninguem_e_admin(tmp_path):
    store = JsonAuthStore(str(tmp_path / "auth.json"))
    auth = AuthService(store)
    auth.register("Ana", "ana@empresa.com", "senha-forte")
    auth.sync_admin_role()
    assert not any(u.is_admin for u in store.list_users())


def test_sync_promove_a_conta_configurada_e_rebaixa_o_admin_antigo(tmp_path):
    store = JsonAuthStore(str(tmp_path / "auth.json"))
    antiga = AuthService(store).register("Ana", "ana@empresa.com", "senha-forte")
    store.update_user(antiga.id, {"role": "admin"})  # admin de antes da regra nova
    dono = AuthService(store).register("Hugo", ADMIN, "senha-forte")  # cadastro sem admin configurado: usuário
    AuthService(store, admin_email=ADMIN).sync_admin_role()
    assert store.user_by_id(dono.id).is_admin
    assert not store.user_by_id(antiga.id).is_admin
    assert sum(u.is_admin for u in store.list_users()) == 1
