import os
import sys
import tempfile

import pytest

# La app lee DATABASE_URL al importarse: se fija ANTES de importar.
_tmp = tempfile.mkdtemp()
# TEST_DATABASE_URL permite probar contra PostgreSQL; por defecto SQLite temporal.
os.environ["DATABASE_URL"] = os.environ.get(
    "TEST_DATABASE_URL", f"sqlite:///{os.path.join(_tmp, 'test.db')}"
)
os.environ["APP_ENV"] = "testing"
os.environ["DEMO_PASSWORD"] = "Clave-Test-1"

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import app as modulo_app  # noqa: E402
from models import db  # noqa: E402
import seed  # noqa: E402


@pytest.fixture(scope="session")
def app():
    modulo_app.app.config["TESTING"] = True
    modulo_app.app.config["UPLOAD_LOCAL"] = os.path.join(_tmp, "uploads")
    seed.cargar_datos()
    return modulo_app.app


@pytest.fixture()
def client(app):
    modulo_app.INTENTOS_LOGIN.clear()
    return app.test_client()


def obtener_token(client, url="/login"):
    client.get(url)
    with client.session_transaction() as sesion:
        return sesion.get("csrf_token")


def login(client, usuario="admin", clave="Clave-Test-1"):
    token = obtener_token(client)
    return client.post(
        "/login",
        data={"username": usuario, "password": clave, "csrf_token": token},
        follow_redirects=False,
    )


@pytest.fixture()
def admin(client):
    login(client, "admin")
    return client


def token_actual(client):
    with client.session_transaction() as sesion:
        return sesion["csrf_token"]


@pytest.fixture(autouse=True)
def contexto(app):
    """Contexto de aplicación para consultar modelos directamente en los tests."""
    with app.app_context():
        yield
