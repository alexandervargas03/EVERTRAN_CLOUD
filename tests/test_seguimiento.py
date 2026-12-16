"""Seguimiento de despachos: ETA, retrasos y línea de tiempo."""

from datetime import datetime, timedelta

from conftest import login, token_actual
from models import (
    db, Despacho, EventoDespacho, Ciguenia, Conductor, VehiculoVIN
)
import app as modulo_app


# ---------------- Reglas de plazo (sin base de datos) ----------------

def _despacho(estado, eta, entrega=None):
    return Despacho(
        estado=estado,
        fecha_despacho=datetime.now() - timedelta(days=2),
        fecha_estimada_entrega=eta,
        fecha_entrega=entrega,
    )


def test_estado_plazo_en_curso():
    ahora = datetime.now()
    assert _despacho("En Curso", ahora + timedelta(hours=3)).estado_plazo == "En plazo"
    atrasado = _despacho("En Curso", ahora - timedelta(hours=3))
    assert atrasado.estado_plazo == "Atrasado"
    assert atrasado.esta_atrasado
    assert timedelta(hours=2, minutes=59) < atrasado.retraso < timedelta(hours=3, minutes=1)
    assert _despacho("En Curso", None).estado_plazo == "Sin ETA"


def test_estado_plazo_entregado():
    eta = datetime(2026, 1, 10, 12, 0)
    a_tiempo = _despacho("Entregado", eta, datetime(2026, 1, 10, 11, 0))
    assert a_tiempo.estado_plazo == "A tiempo" and a_tiempo.retraso is None
    tarde = _despacho("Entregado", eta, datetime(2026, 1, 10, 17, 0))
    assert tarde.estado_plazo == "Con retraso"
    assert tarde.retraso == timedelta(hours=5)


def test_filtro_duracion():
    f = modulo_app.filtro_duracion
    assert f(None) == "—"
    assert f(timedelta(minutes=45)) == "45 min"
    assert f(timedelta(hours=3, minutes=20)) == "3 h 20 min"
    assert f(timedelta(days=1, hours=5)) == "1 d 5 h"


# ---------------- Indicadores y pantallas ----------------

def test_indicadores_con_datos_demo(client):
    plazos = modulo_app.indicadores_plazo()
    grts = {d.numero_grt for d in plazos["atrasados"]}
    assert "GRT-2026-003" in grts
    assert plazos["n_atrasados"] == len(plazos["atrasados"])
    # Los atrasados van primero en la lista de despachos en curso.
    assert plazos["en_curso"][0].esta_atrasado
    assert plazos["porcentaje_a_tiempo"] is None or 0 <= plazos["porcentaje_a_tiempo"] <= 100


def test_seguimiento_y_dashboard_muestran_atrasados(admin):
    r = admin.get("/seguimiento")
    assert r.status_code == 200
    assert b"GRT-2026-003" in r.data and b"Atrasado" in r.data
    r = admin.get("/")
    assert r.status_code == 200
    assert b"Despachos atrasados" in r.data


def test_permisos_seguimiento(client):
    login(client, "gerente")
    assert client.get("/seguimiento").status_code == 200
    client.post("/logout", data={"csrf_token": token_actual(client)})
    login(client, "inspector")
    assert client.get("/seguimiento").status_code == 403


def test_gerente_e_inspector_no_registran_eventos(client):
    despacho = Despacho.query.filter_by(numero_grt="GRT-2026-003").first()
    login(client, "gerente")
    r = client.post("/despachos", data={
        "accion": "evento", "despacho_id": despacho.id,
        "tipo": "Punto de control", "ubicacion": "X",
        "csrf_token": token_actual(client),
    })
    assert r.status_code == 403


# ---------------- Flujo completo: ETA -> eventos -> entrega ----------------

def _recursos_para_despachar():
    ciguena = Ciguenia.query.filter_by(estado_operativo="Disponible").first()
    conductor = Conductor.query.filter_by(estado="Disponible").first()
    vehiculo = next(
        v for v in VehiculoVIN.query.filter_by(estado="Listo para Despacho").all()
        if modulo_app.vehiculo_tiene_pdi_aprobado(v)
    )
    return ciguena, conductor, vehiculo


def _datos_despacho(grt, eta, ciguena, conductor, vehiculo):
    return {
        "accion": "crear", "numero_grt": grt,
        "cliente_id": vehiculo.cliente_id,
        "ciguena_id": ciguena.id, "conductor_id": conductor.id,
        "origen": "Patio Lurín", "destino": "Ica",
        "distancia_km": "300", "tarifa_por_vehiculo": "1000",
        "vehiculos_ids": [vehiculo.id],
        "fecha_estimada_entrega": eta,
    }


def test_despacho_exige_eta_valida(admin):
    ciguena, conductor, vehiculo = _recursos_para_despachar()
    antes = Despacho.query.count()

    # Sin ETA
    datos = _datos_despacho("GRT-TEST-SINETA", "", ciguena, conductor, vehiculo)
    datos["csrf_token"] = token_actual(admin)
    admin.post("/despachos", data=datos)

    # ETA en el pasado
    pasado = (datetime.now() - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M")
    datos = _datos_despacho("GRT-TEST-PASADO", pasado, ciguena, conductor, vehiculo)
    datos["csrf_token"] = token_actual(admin)
    admin.post("/despachos", data=datos)

    assert Despacho.query.count() == antes


def test_flujo_eta_eventos_y_entrega(admin):
    ciguena, conductor, vehiculo = _recursos_para_despachar()
    eta = (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M")

    datos = _datos_despacho("GRT-TEST-FLUJO", eta, ciguena, conductor, vehiculo)
    datos["csrf_token"] = token_actual(admin)
    admin.post("/despachos", data=datos)

    despacho = Despacho.query.filter_by(numero_grt="GRT-TEST-FLUJO").first()
    assert despacho is not None and despacho.estado == "En Curso"
    assert despacho.fecha_estimada_entrega is not None
    assert despacho.estado_plazo == "En plazo"
    assert [e.tipo for e in despacho.eventos] == ["Despacho confirmado"]

    # Incidencia sin descripción: rechazada
    admin.post("/despachos", data={
        "accion": "evento", "despacho_id": despacho.id, "tipo": "Incidencia",
        "csrf_token": token_actual(admin),
    })
    assert EventoDespacho.query.filter_by(despacho_id=despacho.id).count() == 1

    # Tipo inválido: rechazado
    admin.post("/despachos", data={
        "accion": "evento", "despacho_id": despacho.id, "tipo": "Inventado",
        "ubicacion": "X", "csrf_token": token_actual(admin),
    })
    assert EventoDespacho.query.filter_by(despacho_id=despacho.id).count() == 1

    # Incidencia con descripción: aceptada y visible en el detalle
    r = admin.post("/despachos", data={
        "accion": "evento", "despacho_id": despacho.id, "tipo": "Incidencia",
        "descripcion": "Neumático pinchado", "ubicacion": "Cañete",
        "csrf_token": token_actual(admin),
    }, follow_redirects=True)
    assert b"Neum" in r.data and b"Ca" in r.data
    assert EventoDespacho.query.filter_by(despacho_id=despacho.id).count() == 2

    # Entrega dentro del plazo
    admin.post("/despachos", data={
        "accion": "entregar", "despacho_id": despacho.id,
        "csrf_token": token_actual(admin),
    })
    db.session.refresh(despacho)
    assert despacho.estado == "Entregado"
    assert despacho.estado_plazo == "A tiempo"
    assert despacho.eventos[-1].tipo == "Entrega confirmada"

    # Ya entregado: no admite más eventos
    admin.post("/despachos", data={
        "accion": "evento", "despacho_id": despacho.id,
        "tipo": "Punto de control", "ubicacion": "X",
        "csrf_token": token_actual(admin),
    })
    assert EventoDespacho.query.filter_by(despacho_id=despacho.id).count() == 3
