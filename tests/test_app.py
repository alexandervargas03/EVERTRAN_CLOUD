import io
from datetime import date, datetime

from conftest import login, obtener_token, token_actual
from models import db, Despacho, Bitacora, Cliente


# ---------------- Infraestructura cloud ----------------

def test_health_ok(client):
    r = client.get("/health")
    assert r.status_code == 200
    assert r.get_json()["db"] == "ok"


def test_postgres_url_se_normaliza(monkeypatch):
    import app as m
    monkeypatch.setenv("DATABASE_URL", "postgres://u:p@host:5432/db")
    assert m.construir_uri_base_datos() == "postgresql://u:p@host:5432/db"


# ---------------- Autenticación ----------------

def test_sin_sesion_redirige_a_login(client):
    r = client.get("/")
    assert r.status_code == 302 and "/login" in r.headers["Location"]


def test_login_correcto_y_fallido(client):
    assert login(client, "admin").status_code == 302
    client2 = client.application.test_client()
    r = login(client2, "admin", "mala")
    assert r.status_code == 200  # vuelve al formulario


def test_bloqueo_por_intentos(client):
    for _ in range(5):
        login(client, "admin", "mala")
    token = token_actual(client)
    r = client.post("/login", data={"username": "admin", "password": "Clave-Test-1", "csrf_token": token})
    assert r.status_code == 429


def test_next_externo_no_se_sigue(client):
    token = obtener_token(client, "/login?next=https://evil.com")
    r = client.post(
        "/login?next=https://evil.com",
        data={"username": "admin", "password": "Clave-Test-1", "csrf_token": token},
    )
    assert r.status_code == 302 and "evil.com" not in r.headers["Location"]


# ---------------- CSRF ----------------

def test_post_sin_csrf_rechazado(admin):
    r = admin.post("/ciguenas", data={"accion": "crear"})
    assert r.status_code == 400


# ---------------- Roles ----------------

def test_gerente_solo_lectura_y_sin_modulos_operativos(client):
    login(client, "gerente")
    assert client.get("/reportes").status_code == 200
    assert client.get("/ciguenas").status_code == 403
    assert client.get("/bitacora").status_code == 403
    r = client.post("/despachos", data={"accion": "entregar", "csrf_token": token_actual(client)})
    assert r.status_code == 403


def test_inspector_accede_a_pdi_pero_no_a_despachos(client):
    login(client, "inspector")
    assert client.get("/pdi").status_code == 200
    assert client.get("/despachos").status_code == 403


def test_admin_ve_todo(admin):
    for ruta in ["/", "/inventario", "/pdi", "/despachos", "/ciguenas",
                 "/conductores-clientes-gastos", "/reportes", "/bitacora"]:
        assert admin.get(ruta).status_code == 200, ruta


# ---------------- Reglas de negocio ----------------

def test_vin_invalido_rechazado(admin):
    cliente = Cliente.query.first()
    r = admin.post("/inventario", data={
        "accion": "crear", "vin": "ABC", "marca": "X", "modelo": "Y", "color": "Z",
        "anio": 2026, "cliente_id": cliente.id, "estado": "En Puerto Callao",
        "fecha_ingreso": "2026-01-01", "csrf_token": token_actual(admin),
    }, follow_redirects=True)
    assert b"17 caracteres" in r.data


def test_pdi_con_foto_y_bitacora(admin):
    from models import VehiculoVIN
    v = VehiculoVIN.query.filter_by(estado="En Patio Lurín").first() or \
        VehiculoVIN.query.filter(VehiculoVIN.estado.in_(["En Puerto Callao", "En Taller PDI"])).first()
    assert v is not None
    r = admin.post("/pdi", data={
        "vehiculo_id": v.id, "inspector": "Test", "carroceria_ok": "on", "lunas_ok": "on",
        "neumaticos_ok": "on", "accesorios_ok": "on", "nivel_combustible": "60",
        "foto": (io.BytesIO(b"\x89PNG fake"), "evidencia.png"),
        "csrf_token": token_actual(admin),
    }, content_type="multipart/form-data", follow_redirects=True)
    assert b"Aprobado PDI" in r.data
    assert Bitacora.query.filter_by(modulo="pdi").count() >= 1


def test_foto_con_extension_invalida(admin):
    from models import VehiculoVIN
    v = VehiculoVIN.query.filter(VehiculoVIN.estado.in_(["En Puerto Callao", "En Patio Lurín", "En Taller PDI"])).first()
    r = admin.post("/pdi", data={
        "vehiculo_id": v.id, "inspector": "Test", "nivel_combustible": "60",
        "foto": (io.BytesIO(b"x"), "virus.exe"), "csrf_token": token_actual(admin),
    }, content_type="multipart/form-data", follow_redirects=True)
    assert b"JPG, PNG o WEBP" in r.data


# ---------------- Reportes y exportación ----------------

def test_filtro_fecha_fin_es_inclusivo(admin):
    d = Despacho.query.first()
    dia = d.fecha_despacho.strftime("%Y-%m-%d")
    r = admin.get(f"/reportes?fecha_inicio={dia}&fecha_fin={dia}")
    assert d.numero_grt.encode() in r.data


def test_excel_respeta_filtros(admin):
    from openpyxl import load_workbook
    total = Despacho.query.count()
    r = admin.get("/reportes/exportar-excel?fecha_inicio=2000-01-01&fecha_fin=2000-01-02")
    libro = load_workbook(io.BytesIO(r.data))
    assert libro["Despachos"].max_row == 1  # solo cabecera
    r = admin.get("/reportes/exportar-excel")
    libro = load_workbook(io.BytesIO(r.data))
    assert libro["Despachos"].max_row == total + 1


def test_grt_pdf(admin):
    d = Despacho.query.first()
    r = admin.get(f"/despacho/{d.id}/grt.pdf")
    assert r.status_code == 200
    assert r.mimetype == "application/pdf"
    assert r.data.startswith(b"%PDF")


def test_404_muestra_pagina(admin):
    r = admin.get("/no-existe")
    assert r.status_code == 404
    assert b"404" in r.data


# ---------- Mapa de seguimiento ----------

def test_api_mapa_en_curso_y_detalle(client):
    login(client)
    r = client.get("/api/mapa/en-curso")
    assert r.status_code == 200
    lista = r.get_json()
    assert lista and all("origen" in d and "fraccion" in d for d in lista)
    assert any(d["destino"] for d in lista)  # ciudades reconocidas (Arequipa, Cusco...)

    d = lista[0]
    r = client.get(f"/api/despacho/{d['id']}/mapa")
    assert r.status_code == 200
    assert r.get_json()["grt"] == d["grt"]


def test_api_posicion_gps(client):
    login(client)
    token = token_actual(client)
    d = client.get("/api/mapa/en-curso").get_json()[0]
    url = f"/api/despacho/{d['id']}/posicion"
    cab = {"X-CSRF-Token": token}

    r = client.post(url, json={"lat": -13.0, "lng": -75.5, "velocidad": 20}, headers=cab)
    assert r.status_code == 200
    assert client.get(f"/api/despacho/{d['id']}/mapa").get_json()["posicion"]["lat"] == -13.0

    # fuera del área, datos inválidos y sin CSRF se rechazan
    assert client.post(url, json={"lat": 40, "lng": 10}, headers=cab).status_code == 400
    assert client.post(url, json={"lat": "x"}, headers=cab).status_code == 400
    assert client.post(url, json={"lat": -13, "lng": -75}).status_code == 400


def test_gerente_no_puede_enviar_posicion(client):
    login(client, "gerente")
    token = token_actual(client)
    r = client.post("/api/despacho/1/posicion", json={"lat": -13, "lng": -75},
                    headers={"X-CSRF-Token": token})
    assert r.status_code == 403


def test_pagina_simulacion(client):
    login(client)
    r = client.get("/simulacion")
    assert r.status_code == 200
    assert b"Simulaci" in r.data and b"sim-mapa" in r.data


def test_inspector_no_ve_simulacion(client):
    login(client, "inspector")
    assert client.get("/simulacion").status_code == 403
