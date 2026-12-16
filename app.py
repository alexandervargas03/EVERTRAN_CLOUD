
import os
from datetime import datetime, date, timedelta
from decimal import Decimal, InvalidOperation

from flask import (
    Flask,
    render_template,
    request,
    redirect,
    url_for,
    flash,
    send_file,
    session,
    abort,
    jsonify,
    g
)

from sqlalchemy import func, inspect, text
from sqlalchemy.orm import joinedload, selectinload

from models import (
    PosicionGPS,
    db,
    Cliente,
    Ciguenia,
    Conductor,
    VehiculoVIN,
    InspeccionPDI,
    Despacho,
    EventoDespacho,
    GastoOperativo,
    Usuario,
    Bitacora
)

import secrets
import logging
from functools import wraps
from urllib.parse import urlparse

from werkzeug.middleware.proxy_fix import ProxyFix

from storage import guardar_foto, url_visible

from io import BytesIO
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.utils import get_column_letter

# ============================================================
# 1. CONFIGURACIÓN GENERAL
# ============================================================

app = Flask(__name__)

# Detrás de un Application Load Balancer (AWS) la IP y el esquema reales
# llegan en cabeceras X-Forwarded-*.
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

ENTORNO = os.environ.get("APP_ENV", "development")


def construir_uri_base_datos():
    """
    12-factor: la base de datos se configura por DATABASE_URL.
    - AWS RDS PostgreSQL: postgresql://usuario:clave@host:5432/evertran
    - Sin variable: SQLite local para desarrollo.
    """

    url = os.environ.get("DATABASE_URL", "").strip()

    if url:
        # Algunos proveedores entregan "postgres://", SQLAlchemy exige "postgresql://"
        if url.startswith("postgres://"):
            url = url.replace("postgres://", "postgresql://", 1)

        return url

    os.makedirs(app.instance_path, exist_ok=True)

    ruta_db = os.path.join(app.instance_path, "evertran_cloud.db")

    return "sqlite:///" + ruta_db.replace("\\", "/")


secret_key = os.environ.get("SECRET_KEY")

if not secret_key:
    if ENTORNO == "production":
        raise RuntimeError(
            "Define la variable de entorno SECRET_KEY en producción."
        )

    secret_key = "evertran-cloud-clave-solo-desarrollo"

app.config["SECRET_KEY"] = secret_key
app.config["SQLALCHEMY_DATABASE_URI"] = construir_uri_base_datos()
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
app.config["SQLALCHEMY_ENGINE_OPTIONS"] = {"pool_pre_ping": True}
app.config["MAX_CONTENT_LENGTH"] = 8 * 1024 * 1024  # fotos de hasta 8 MB
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
# Poner SESSION_COOKIE_SECURE=1 cuando el sitio se sirva por HTTPS (ALB + ACM).
# Con HTTP (demo sin dominio) una cookie "Secure" impediría iniciar sesión.
app.config["SESSION_COOKIE_SECURE"] = os.environ.get("SESSION_COOKIE_SECURE", "0") == "1"
app.config["UPLOAD_LOCAL"] = os.path.join(app.static_folder or "static", "uploads")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s"
)

db.init_app(app)


def asegurar_esquema():
    """
    db.create_all() crea tablas nuevas pero NO agrega columnas a tablas que ya
    existen. Esta función añade, de forma idempotente, las columnas nuevas para
    que una base ya desplegada (RDS / volumen de Docker) siga funcionando sin
    borrar datos. Para cambios mayores, el siguiente paso es Flask-Migrate.
    """

    try:
        columnas = {c["name"] for c in inspect(db.engine).get_columns("despachos")}

        if "fecha_estimada_entrega" not in columnas:
            db.session.execute(text(
                "ALTER TABLE despachos ADD COLUMN fecha_estimada_entrega TIMESTAMP"
            ))
            db.session.commit()

        for col in ("origen_lat", "origen_lng", "destino_lat", "destino_lng"):
            if col not in columnas:
                db.session.execute(text(
                    f"ALTER TABLE despachos ADD COLUMN {col} DOUBLE PRECISION"
                ))
                db.session.commit()

    except Exception:
        # Con varios workers, otro proceso pudo agregarla primero.
        db.session.rollback()
        app.logger.warning("No se pudo verificar las columnas nuevas de despachos")


with app.app_context():
    db.create_all()
    asegurar_esquema()


# ============================================================
# 2. CONSTANTES DEL SISTEMA
# ============================================================

ESTADOS_VEHICULO = [
    "En Puerto Callao",
    "En Patio Lurín",
    "En Taller PDI",
    "Listo para Despacho",
    "En Tránsito",
    "Entregado"
]

ESTADOS_CIGUENA = [
    "Disponible",
    "En Ruta",
    "Mantenimiento"
]

ESTADOS_CONDUCTOR = [
    "Disponible",
    "En Ruta",
    "Inactivo"
]

DICTAMENES_PDI = [
    "Aprobado PDI",
    "Observado"
]

CATEGORIAS_GASTO = [
    "Combustible",
    "Peajes",
    "Viáticos",
    "Mantenimiento",
    "Otros"
]


# ============================================================
# 3. FUNCIONES AUXILIARES
# ============================================================

def convertir_decimal(valor, nombre="monto"):

    try:
        numero = Decimal(str(valor).replace(",", "."))

        if not numero.is_finite():
            raise ValueError(f"El campo {nombre} no es válido.")

        return numero

    except (InvalidOperation, ValueError):
        raise ValueError(f"El campo {nombre} debe ser numérico.")


def convertir_fecha(valor):

    try:
        return datetime.strptime(valor, "%Y-%m-%d").date()

    except (ValueError, TypeError):
        raise ValueError("La fecha ingresada no es válida.")


def convertir_fecha_hora(valor):
    """Convierte el valor de un <input type="datetime-local"> (AAAA-MM-DDTHH:MM)."""

    valor = (valor or "").strip()

    if not valor:
        return None

    try:
        return datetime.strptime(valor, "%Y-%m-%dT%H:%M")

    except ValueError:
        raise ValueError("La fecha y hora ingresadas no son válidas.")


def agregar_evento(despacho, tipo, descripcion="", ubicacion="", fecha=None):
    """Agrega un evento a la línea de tiempo del despacho (el commit lo hace quien llama)."""

    usuario = getattr(getattr(g, "usuario", None), "username", None)

    despacho.eventos.append(EventoDespacho(
        tipo=tipo,
        descripcion=(descripcion or "")[:300] or None,
        ubicacion=(ubicacion or "")[:120] or None,
        usuario=usuario,
        fecha=fecha or datetime.now()
    ))


@app.template_filter("duracion")
def filtro_duracion(valor):
    """timedelta -> '1 d 5 h' / '3 h 20 min' / '45 min'."""

    if valor is None:
        return "—"

    minutos = int(valor.total_seconds() // 60)
    dias, resto = divmod(minutos, 1440)
    horas, mins = divmod(resto, 60)

    if dias:
        return f"{dias} d {horas} h"

    if horas:
        return f"{horas} h {mins} min"

    return f"{mins} min"


def obtener_vin(vin):

    vin = (vin or "").strip().upper()

    if len(vin) != 17:
        raise ValueError("El VIN debe tener exactamente 17 caracteres.")

    if not vin.isalnum():
        raise ValueError("El VIN solo puede contener letras y números.")

    if any(letra in vin for letra in ["I", "O", "Q"]):
        raise ValueError("El VIN no puede contener las letras I, O o Q.")

    return vin


def ultima_inspeccion(vehiculo):

    return InspeccionPDI.query.filter_by(
        vehiculo_id=vehiculo.id
    ).order_by(
        InspeccionPDI.fecha_inspeccion.desc(),
        InspeccionPDI.id.desc()
    ).first()


def vehiculo_tiene_pdi_aprobado(vehiculo):

    inspeccion = ultima_inspeccion(vehiculo)

    return (
        inspeccion is not None
        and inspeccion.dictamen == "Aprobado PDI"
        and inspeccion.carroceria_ok
        and inspeccion.lunas_ok
        and inspeccion.neumaticos_ok
        and inspeccion.accesorios_ok
    )


def obtener_despacho_activo(ciguena_id):

    return Despacho.query.filter(
        Despacho.ciguena_id == ciguena_id,
        Despacho.estado == "En Curso"
    ).first()


def obtener_despacho_activo_conductor(conductor_id):

    return Despacho.query.filter(
        Despacho.conductor_id == conductor_id,
        Despacho.estado == "En Curso"
    ).first()


def sincronizar_estado_flota():

    ciguenas = Ciguenia.query.all()

    for ciguena in ciguenas:

        despacho = obtener_despacho_activo(ciguena.id)

        if despacho:
            ciguena.estado_operativo = "En Ruta"

        elif ciguena.estado_operativo == "En Ruta":
            ciguena.estado_operativo = "Disponible"

    conductores = Conductor.query.all()

    for conductor in conductores:

        despacho = obtener_despacho_activo_conductor(conductor.id)

        if despacho:
            conductor.estado = "En Ruta"

        elif conductor.estado == "En Ruta":
            conductor.estado = "Disponible"


def calcular_indicadores():

    total_vehiculos = VehiculoVIN.query.count()

    unidades_patio = VehiculoVIN.query.filter_by(
        estado="En Patio Lurín"
    ).count()

    unidades_taller = VehiculoVIN.query.filter_by(
        estado="En Taller PDI"
    ).count()

    unidades_transito = VehiculoVIN.query.filter_by(
        estado="En Tránsito"
    ).count()

    ciguenas_operativas = Ciguenia.query.filter(
        Ciguenia.estado_operativo != "Mantenimiento"
    ).all()

    capacidad_total = sum(
        ciguena.capacidad_maxima
        for ciguena in ciguenas_operativas
    )

    despachos_activos = Despacho.query.filter_by(
        estado="En Curso"
    ).all()

    unidades_cargadas = sum(
        len(despacho.vehiculos)
        for despacho in despachos_activos
    )

    ocupacion = (
        (unidades_cargadas / capacidad_total) * 100
        if capacidad_total > 0
        else 0
    )

    total_inspecciones = InspeccionPDI.query.count()

    inspecciones_aprobadas = InspeccionPDI.query.filter_by(
        dictamen="Aprobado PDI"
    ).count()

    tasa_cero_danos = (
        (inspecciones_aprobadas / total_inspecciones) * 100
        if total_inspecciones > 0
        else 0
    )

    ingresos = db.session.query(
        func.coalesce(func.sum(Despacho.flete_total), 0)
    ).scalar()

    gastos = db.session.query(
        func.coalesce(func.sum(GastoOperativo.monto), 0)
    ).scalar()

    ingresos_netos = Decimal(str(ingresos)) - Decimal(str(gastos))

    return {
        "total_vehiculos": total_vehiculos,
        "unidades_patio": unidades_patio,
        "unidades_taller": unidades_taller,
        "unidades_transito": unidades_transito,
        "ocupacion_flota": round(ocupacion, 2),
        "tasa_cero_danos": round(tasa_cero_danos, 2),
        "ingresos_netos": ingresos_netos,
        "ingresos_totales": Decimal(str(ingresos)),
        "gastos_totales": Decimal(str(gastos)),
        "capacidad_total": capacidad_total,
        "unidades_cargadas": unidades_cargadas
    }


def indicadores_plazo():
    """
    Indicadores de cumplimiento de plazos (retrasos y visibilidad).
    Todo se calcula con los datos reales de los despachos: nada es estimado.
    """

    en_curso = Despacho.query.options(
        joinedload(Despacho.cliente),
        joinedload(Despacho.ciguena),
        joinedload(Despacho.conductor),
        selectinload(Despacho.vehiculos),
        selectinload(Despacho.eventos)
    ).filter_by(estado="En Curso").all()

    # Atrasados primero (mayor retraso arriba), luego por ETA más próxima; sin ETA al final.
    def orden(d):
        if d.esta_atrasado:
            return (0, -d.retraso.total_seconds())
        if d.fecha_estimada_entrega:
            return (1, d.fecha_estimada_entrega.timestamp())
        return (2, 0)

    en_curso.sort(key=orden)

    atrasados = [d for d in en_curso if d.esta_atrasado]

    entregados = db.session.query(
        Despacho.fecha_despacho,
        Despacho.fecha_entrega,
        Despacho.fecha_estimada_entrega
    ).filter(
        Despacho.estado == "Entregado",
        Despacho.fecha_entrega.isnot(None)
    ).all()

    con_eta = [f for f in entregados if f.fecha_estimada_entrega]
    a_tiempo = [f for f in con_eta if f.fecha_entrega <= f.fecha_estimada_entrega]
    con_retraso = [f for f in con_eta if f.fecha_entrega > f.fecha_estimada_entrega]

    ciclos = [
        f.fecha_entrega - f.fecha_despacho
        for f in entregados
        if f.fecha_despacho and f.fecha_entrega >= f.fecha_despacho
    ]

    def promedio(lista):
        return sum(lista, timedelta()) / len(lista) if lista else None

    return {
        "en_curso": en_curso,
        "atrasados": atrasados,
        "n_en_curso": len(en_curso),
        "n_atrasados": len(atrasados),
        "n_en_plazo": sum(1 for d in en_curso if d.estado_plazo == "En plazo"),
        "n_sin_eta": sum(1 for d in en_curso if d.estado_plazo == "Sin ETA"),
        "entregas_con_eta": len(con_eta),
        "porcentaje_a_tiempo": (
            round(len(a_tiempo) / len(con_eta) * 100, 1) if con_eta else None
        ),
        "retraso_promedio": promedio(
            [f.fecha_entrega - f.fecha_estimada_entrega for f in con_retraso]
        ),
        "ciclo_promedio": promedio(ciclos)
    }


# ============================================================
# 3B. SEGURIDAD: SESIÓN, CSRF, ROLES Y BITÁCORA
# ============================================================

ROLES = ["admin", "gerente", "operador", "inspector"]

# Qué roles pueden VER (GET) cada módulo
PERMISOS_LECTURA = {
    "dashboard": ["admin", "gerente", "operador", "inspector"],
    "inventario": ["admin", "operador", "inspector"],
    "pdi": ["admin", "inspector"],
    "despachos": ["admin", "operador", "gerente"],
    "seguimiento": ["admin", "operador", "gerente"],
    "detalle_despacho": ["admin", "operador", "gerente"],
    "grt_pdf": ["admin", "operador", "gerente"],
    "simulacion": ["admin", "operador", "gerente"],
    "api_mapa_despacho": ["admin", "operador", "gerente"],
    "api_mapa_en_curso": ["admin", "operador", "gerente"],
    "ciguenas": ["admin", "operador"],
    "conductores_clientes_gastos": ["admin", "operador"],
    "reportes": ["admin", "gerente"],
    "exportar_reportes_excel": ["admin", "gerente"],
    "bitacora": ["admin"],
}

# Qué roles pueden MODIFICAR (POST). El gerente es de solo lectura.
PERMISOS_ESCRITURA = {
    "api_posicion": ["admin", "operador"],
    "inventario": ["admin", "operador"],
    "pdi": ["admin", "inspector"],
    "despachos": ["admin", "operador"],
    "ciguenas": ["admin", "operador"],
    "conductores_clientes_gastos": ["admin", "operador"],
}

ENDPOINTS_PUBLICOS = {"login", "health", "static"}

TIPOS_EVENTO_MANUAL = ["Punto de control", "Incidencia", "Llegada al destino"]

# Días de anticipación para avisar el vencimiento de la revisión técnica.
ALERTA_REVISION_DIAS = 30

INTENTOS_LOGIN = {}
MAX_INTENTOS = 5
VENTANA_BLOQUEO = 300  # segundos


def token_csrf():

    if "csrf_token" not in session:
        session["csrf_token"] = secrets.token_hex(32)

    return session["csrf_token"]


def puede_ver(endpoint):

    usuario = getattr(g, "usuario", None)

    return bool(
        usuario
        and usuario.rol in PERMISOS_LECTURA.get(endpoint, [])
    )


def destino_seguro(destino):
    """Evita open redirect: solo rutas internas."""

    if not destino:
        return None

    partes = urlparse(destino)

    if partes.netloc or partes.scheme or not destino.startswith("/"):
        return None

    return destino


def ip_cliente():
    return request.remote_addr or "desconocida"


def login_bloqueado(ip):

    ahora = datetime.now().timestamp()

    intentos = [
        t for t in INTENTOS_LOGIN.get(ip, [])
        if ahora - t < VENTANA_BLOQUEO
    ]

    INTENTOS_LOGIN[ip] = intentos

    return len(intentos) >= MAX_INTENTOS


def registrar_bitacora(modulo, accion, detalle="", usuario=None, rol=None):

    try:
        u = usuario or getattr(g, "usuario", None)

        db.session.add(Bitacora(
            usuario=getattr(u, "username", u) or "anonimo",
            rol=getattr(u, "rol", rol),
            modulo=modulo,
            accion=accion,
            detalle=(detalle or "")[:300],
            ip=ip_cliente()
        ))

        db.session.commit()

    except Exception:
        db.session.rollback()
        app.logger.exception("No se pudo escribir la bitácora")


@app.before_request
def proteger_peticion():

    endpoint = request.endpoint

    if endpoint is None or endpoint == "static":
        return

    # ---------- CSRF en toda petición que modifica datos ----------
    if request.method in ("POST", "PUT", "PATCH", "DELETE"):

        enviado = (
            request.form.get("csrf_token")
            or request.headers.get("X-CSRF-Token")
            or ""
        )

        if not secrets.compare_digest(enviado, session.get("csrf_token", "")):
            abort(400, description="Token CSRF inválido o ausente.")

    if endpoint in ENDPOINTS_PUBLICOS:
        return

    # ---------- Autenticación ----------
    g.usuario = None

    usuario_id = session.get("usuario_id")

    if usuario_id:
        usuario = db.session.get(Usuario, usuario_id)

        if usuario and usuario.activo:
            g.usuario = usuario

    if g.usuario is None:
        session.pop("usuario_id", None)

        if request.method == "GET":
            return redirect(url_for("login", next=request.full_path.rstrip("?")))

        return redirect(url_for("login"))

    # ---------- Autorización por rol ----------
    if request.method == "GET":
        permitidos = PERMISOS_LECTURA.get(endpoint)
    else:
        permitidos = PERMISOS_ESCRITURA.get(endpoint)

    if permitidos is not None and g.usuario.rol not in permitidos:
        registrar_bitacora(
            endpoint, "acceso_denegado", f"{request.method} {request.path}"
        )
        abort(403)


@app.after_request
def auditar_y_endurecer(respuesta):

    # Cabeceras de seguridad básicas
    respuesta.headers.setdefault("X-Content-Type-Options", "nosniff")
    respuesta.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    respuesta.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    respuesta.headers.setdefault("Permissions-Policy", "geolocation=(), microphone=(), camera=()")
    if request.is_secure:
        respuesta.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")

    # Bitácora automática de operaciones exitosas
    endpoint = request.endpoint

    if (
        request.method == "POST"
        and endpoint not in ENDPOINTS_PUBLICOS
        and getattr(g, "usuario", None) is not None
        and respuesta.status_code in (301, 302, 303)
    ):
        mensajes = session.get("_flashes", [])

        if mensajes and mensajes[-1][0] in ("success", "warning"):
            registrar_bitacora(
                endpoint,
                request.form.get("accion", "registrar"),
                mensajes[-1][1]
            )

    return respuesta


@app.context_processor
def variables_globales():

    return {
        "csrf_token": token_csrf,
        "usuario_actual": getattr(g, "usuario", None),
        "puede_ver": puede_ver,
        "entorno": ENTORNO,
    }


# ------------------------------------------------------------
# Login / Logout / Health
# ------------------------------------------------------------

@app.route("/login", methods=["GET", "POST"])
def login():

    token_csrf()

    if request.method == "POST":

        ip = ip_cliente()

        if login_bloqueado(ip):
            flash(
                "Demasiados intentos fallidos. Espera 5 minutos.",
                "danger"
            )
            return render_template("login.html"), 429

        username = request.form.get("username", "").strip().lower()
        password = request.form.get("password", "")

        usuario = Usuario.query.filter_by(username=username).first()

        if usuario and usuario.activo and usuario.check_password(password):

            INTENTOS_LOGIN.pop(ip, None)

            session.clear()
            session["usuario_id"] = usuario.id
            session["csrf_token"] = secrets.token_hex(32)

            registrar_bitacora("login", "ingreso", "Inicio de sesión", usuario=usuario)

            return redirect(
                destino_seguro(request.args.get("next"))
                or url_for("dashboard")
            )

        INTENTOS_LOGIN.setdefault(ip, []).append(datetime.now().timestamp())

        registrar_bitacora(
            "login", "fallido", f"Usuario: {username}", usuario=username or "anonimo"
        )

        flash("Usuario o contraseña incorrectos.", "danger")

    return render_template("login.html")


@app.route("/logout", methods=["POST"])
def logout():

    registrar_bitacora("login", "salida", "Cierre de sesión")

    session.clear()

    return redirect(url_for("login"))


@app.route("/health")
def health():
    """Chequeo de salud para el Application Load Balancer / Docker."""

    try:
        db.session.execute(db.text("SELECT 1"))
        return jsonify(status="ok", db="ok", entorno=ENTORNO), 200

    except Exception:
        app.logger.exception("Health check falló")
        return jsonify(status="error", db="down"), 503


@app.route("/bitacora")
def bitacora():

    usuario_f = request.args.get("usuario", "").strip()
    modulo_f = request.args.get("modulo", "").strip()

    consulta = Bitacora.query

    if usuario_f:
        consulta = consulta.filter(Bitacora.usuario.ilike(f"%{usuario_f}%"))

    if modulo_f:
        consulta = consulta.filter(Bitacora.modulo == modulo_f)

    registros = consulta.order_by(Bitacora.id.desc()).limit(300).all()

    modulos = [
        m[0] for m in db.session.query(Bitacora.modulo).distinct().order_by(Bitacora.modulo)
    ]

    return render_template(
        "bitacora.html",
        registros=registros,
        modulos=modulos,
        usuario_f=usuario_f,
        modulo_f=modulo_f
    )


# ============================================================
# 4. DASHBOARD GERENCIAL
# ============================================================

@app.route("/")
def dashboard():

    indicadores = calcular_indicadores()

    estados = [
        "En Puerto Callao",
        "En Patio Lurín",
        "En Taller PDI",
        "Listo para Despacho",
        "En Tránsito",
        "Entregado"
    ]

    cantidades_estados = [
        VehiculoVIN.query.filter_by(estado=estado).count()
        for estado in estados
    ]

    ingresos_por_despacho = []
    gastos_por_despacho = []
    etiquetas_rentabilidad = []

    despachos_grafico = Despacho.query.order_by(
        Despacho.fecha_despacho.asc()
    ).all()

    for despacho in despachos_grafico:

        etiquetas_rentabilidad.append(despacho.numero_grt)

        ingresos_por_despacho.append(float(despacho.flete_total))

        gastos_por_despacho.append(float(despacho.total_gastos))

    ultimos_despachos = Despacho.query.options(
        joinedload(Despacho.ciguena),
        joinedload(Despacho.conductor),
        joinedload(Despacho.cliente),
        joinedload(Despacho.vehiculos)
    ).order_by(
        Despacho.fecha_despacho.desc()
    ).limit(5).all()

    return render_template(
    "dashboard.html",
    fecha_actual=date.today(),
    indicadores=indicadores,
    estados=estados,
    cantidades_estados=cantidades_estados,
    etiquetas_rentabilidad=etiquetas_rentabilidad,
    ingresos_por_despacho=ingresos_por_despacho,
    gastos_por_despacho=gastos_por_despacho,
    ultimos_despachos=ultimos_despachos,
    plazos=indicadores_plazo()
)


# ------------------------------------------------------------
# Seguimiento: visibilidad de despachos en curso y retrasos
# ------------------------------------------------------------

@app.route("/seguimiento")
def seguimiento():

    plazos = indicadores_plazo()

    limite = date.today() + timedelta(days=ALERTA_REVISION_DIAS)

    revisiones_por_vencer = Ciguenia.query.filter(
        Ciguenia.vencimiento_revision_tecnica <= limite
    ).order_by(Ciguenia.vencimiento_revision_tecnica).all()

    incidencias = EventoDespacho.query.options(
        joinedload(EventoDespacho.despacho)
    ).filter_by(tipo="Incidencia").order_by(
        EventoDespacho.id.desc()
    ).limit(5).all()

    return render_template(
        "seguimiento.html",
        plazos=plazos,
        hoy=date.today(),
        dias_alerta=ALERTA_REVISION_DIAS,
        revisiones_por_vencer=revisiones_por_vencer,
        incidencias=incidencias
    )


# ============================================================
# 5. MÓDULO FLOTA CIGÜEÑA
# ============================================================

@app.route("/ciguenas", methods=["GET", "POST"])
def ciguenas():

    if request.method == "POST":

        try:

            accion = request.form.get("accion", "crear")

            if accion == "crear":

                placa_tracto = request.form.get(
                    "placa_tracto", ""
                ).strip().upper()

                placa_remolque = request.form.get(
                    "placa_remolque", ""
                ).strip().upper()

                if not placa_tracto or not placa_remolque:
                    raise ValueError("Debes ingresar ambas placas.")

                if Ciguenia.query.filter_by(
                    placa_tracto=placa_tracto
                ).first():
                    raise ValueError("La placa del tracto ya existe.")

                if Ciguenia.query.filter_by(
                    placa_remolque=placa_remolque
                ).first():
                    raise ValueError("La placa del remolque ya existe.")

                capacidad = int(
                    request.form.get("capacidad_maxima", 0)
                )

                if capacidad <= 0:
                    raise ValueError("La capacidad debe ser mayor que cero.")

                estado = request.form.get(
                    "estado_operativo", "Disponible"
                )

                if estado not in ESTADOS_CIGUENA:
                    raise ValueError("Estado operativo no válido.")

                ciguena = Ciguenia(
                    placa_tracto=placa_tracto,
                    placa_remolque=placa_remolque,
                    marca=request.form.get("marca", "").strip(),
                    modelo=request.form.get("modelo", "").strip(),
                    capacidad_maxima=capacidad,
                    estado_operativo=estado,
                    vencimiento_revision_tecnica=convertir_fecha(
                        request.form.get("vencimiento_revision_tecnica")
                    ),
                    observaciones=request.form.get("observaciones", "").strip()
                )

                if not ciguena.marca or not ciguena.modelo:
                    raise ValueError("Debes ingresar marca y modelo.")

                db.session.add(ciguena)

                flash("Cigüeña registrada correctamente.", "success")

            elif accion == "editar":

                ciguena = db.session.get(
                    Ciguenia,
                    int(request.form.get("id"))
                )

                if not ciguena:
                    raise ValueError("No se encontró la cigüeña.")

                if obtener_despacho_activo(ciguena.id):
                    raise ValueError(
                        "No puedes modificar una cigüeña con despacho activo."
                    )

                ciguena.marca = request.form.get("marca", "").strip()
                ciguena.modelo = request.form.get("modelo", "").strip()
                ciguena.capacidad_maxima = int(
                    request.form.get("capacidad_maxima", 0)
                )

                if ciguena.capacidad_maxima <= 0:
                    raise ValueError("La capacidad debe ser mayor que cero.")

                estado = request.form.get(
                    "estado_operativo", "Disponible"
                )

                if estado not in ESTADOS_CIGUENA:
                    raise ValueError("Estado operativo no válido.")

                ciguena.estado_operativo = estado

                ciguena.vencimiento_revision_tecnica = convertir_fecha(
                    request.form.get("vencimiento_revision_tecnica")
                )

                ciguena.observaciones = request.form.get(
                    "observaciones", ""
                ).strip()

                flash("Cigüeña actualizada correctamente.", "success")

            elif accion == "estado":

                ciguena = db.session.get(
                    Ciguenia,
                    int(request.form.get("id"))
                )

                if not ciguena:
                    raise ValueError("No se encontró la cigüeña.")

                nuevo_estado = request.form.get("estado_operativo")

                if nuevo_estado not in ESTADOS_CIGUENA:
                    raise ValueError("Estado operativo no válido.")

                if obtener_despacho_activo(ciguena.id):
                    raise ValueError(
                        "La cigüeña tiene un despacho activo."
                    )

                ciguena.estado_operativo = nuevo_estado

                flash("Estado de la cigüeña actualizado.", "success")

            elif accion == "eliminar":

                ciguena = db.session.get(
                    Ciguenia,
                    int(request.form.get("id"))
                )

                if not ciguena:
                    raise ValueError("No se encontró la cigüeña.")

                if ciguena.despachos:
                    raise ValueError(
                        "No puedes eliminar una cigüeña con historial de despachos."
                    )

                db.session.delete(ciguena)

                flash("Cigüeña eliminada correctamente.", "success")

            else:
                raise ValueError("Acción no reconocida.")

            db.session.commit()

        except (ValueError, TypeError) as error:

            db.session.rollback()
            flash(str(error), "danger")

        except Exception:

            db.session.rollback()
            flash("No se pudo procesar la operación de la flota.", "danger")

        return redirect(url_for("ciguenas"))

    lista_ciguenas = Ciguenia.query.order_by(
        Ciguenia.id.desc()
    ).all()

    return render_template(
        "ciguenas.html",
        ciguenas=lista_ciguenas,
        estados_ciguena=ESTADOS_CIGUENA,
        today=date.today()
    )


# ============================================================
# 6. MÓDULO INVENTARIO VEHICULAR VIN
# ============================================================

@app.route("/inventario", methods=["GET", "POST"])
def inventario():

    if request.method == "POST":

        try:

            accion = request.form.get("accion", "crear")

            if accion == "crear":

                vin = obtener_vin(request.form.get("vin"))

                if VehiculoVIN.query.filter_by(vin=vin).first():
                    raise ValueError("El VIN ya está registrado.")

                cliente = db.session.get(
                    Cliente,
                    int(request.form.get("cliente_id"))
                )

                if not cliente:
                    raise ValueError("Selecciona un cliente válido.")

                estado = request.form.get(
                    "estado", "En Puerto Callao"
                )

                if estado not in ESTADOS_VEHICULO:
                    raise ValueError("Estado del vehículo no válido.")

                if estado in ["Listo para Despacho", "En Tránsito", "Entregado"]:
                    raise ValueError(
                        "Los estados de despacho se actualizan mediante el módulo TMS."
                    )

                vehiculo = VehiculoVIN(
                    vin=vin,
                    marca=request.form.get("marca", "").strip(),
                    modelo=request.form.get("modelo", "").strip(),
                    color=request.form.get("color", "").strip(),
                    anio=int(request.form.get("anio", 2026)),
                    cliente_id=cliente.id,
                    ubicacion_patio=request.form.get(
                        "ubicacion_patio", ""
                    ).strip() or None,
                    estado=estado,
                    fecha_ingreso=convertir_fecha(
                        request.form.get("fecha_ingreso")
                    ),
                    observaciones=request.form.get(
                        "observaciones", ""
                    ).strip()
                )

                if not vehiculo.marca or not vehiculo.modelo:
                    raise ValueError("La marca y el modelo son obligatorios.")

                if vehiculo.anio < 1900 or vehiculo.anio > 2100:
                    raise ValueError("El año del vehículo no es válido.")

                db.session.add(vehiculo)

                flash("Vehículo registrado correctamente.", "success")

            elif accion == "editar":

                vehiculo = db.session.get(
                    VehiculoVIN,
                    int(request.form.get("id"))
                )

                if not vehiculo:
                    raise ValueError("No se encontró el vehículo.")

                if vehiculo.estado in ["En Tránsito", "Entregado"]:
                    raise ValueError(
                        "No puedes editar un vehículo en tránsito o entregado."
                    )

                cliente = db.session.get(
                    Cliente,
                    int(request.form.get("cliente_id"))
                )

                if not cliente:
                    raise ValueError("Selecciona un cliente válido.")

                estado = request.form.get("estado")

                if estado not in ESTADOS_VEHICULO:
                    raise ValueError("Estado del vehículo no válido.")

                if estado in ["Listo para Despacho", "En Tránsito", "Entregado"]:
                    raise ValueError(
                        "Utiliza los módulos PDI y TMS para actualizar este estado."
                    )

                vehiculo.marca = request.form.get("marca", "").strip()
                vehiculo.modelo = request.form.get("modelo", "").strip()
                vehiculo.color = request.form.get("color", "").strip()
                vehiculo.anio = int(request.form.get("anio", 2026))
                vehiculo.cliente_id = cliente.id
                vehiculo.ubicacion_patio = request.form.get(
                    "ubicacion_patio", ""
                ).strip() or None
                vehiculo.estado = estado
                vehiculo.fecha_ingreso = convertir_fecha(
                    request.form.get("fecha_ingreso")
                )
                vehiculo.observaciones = request.form.get(
                    "observaciones", ""
                ).strip()

                flash("Vehículo actualizado correctamente.", "success")

            elif accion == "eliminar":

                vehiculo = db.session.get(
                    VehiculoVIN,
                    int(request.form.get("id"))
                )

                if not vehiculo:
                    raise ValueError("No se encontró el vehículo.")

                if vehiculo.despachos:
                    raise ValueError(
                        "No puedes eliminar un vehículo con historial de despachos."
                    )

                db.session.delete(vehiculo)

                flash("Vehículo eliminado correctamente.", "success")

            else:
                raise ValueError("Acción no reconocida.")

            db.session.commit()

        except (ValueError, TypeError) as error:

            db.session.rollback()
            flash(str(error), "danger")

        except Exception:

            db.session.rollback()
            flash("No se pudo procesar el inventario vehicular.", "danger")

        return redirect(url_for("inventario"))

    busqueda = request.args.get("buscar", "").strip()

    consulta = VehiculoVIN.query.options(
        joinedload(VehiculoVIN.cliente),
        joinedload(VehiculoVIN.inspecciones)
    )

    if busqueda:

        consulta = consulta.filter(
            db.or_(
                VehiculoVIN.vin.ilike(f"%{busqueda}%"),
                VehiculoVIN.marca.ilike(f"%{busqueda}%"),
                VehiculoVIN.modelo.ilike(f"%{busqueda}%")
            )
        )

    lista_vehiculos = consulta.order_by(
        VehiculoVIN.id.desc()
    ).all()

    return render_template(
        "inventario_vin.html",
        vehiculos=lista_vehiculos,
        clientes=Cliente.query.order_by(Cliente.razon_social).all(),
        estados_vehiculo=ESTADOS_VEHICULO,
        busqueda=busqueda,
        ultima_inspeccion=ultima_inspeccion
    )


# ============================================================
# 7. MÓDULO INSPECCIÓN PDI
# ============================================================

@app.route("/pdi", methods=["GET", "POST"])
def pdi():

    if request.method == "POST":

        try:

            vehiculo = db.session.get(
                VehiculoVIN,
                int(request.form.get("vehiculo_id"))
            )

            if not vehiculo:
                raise ValueError("No se encontró el vehículo.")

            if vehiculo.estado in ["En Tránsito", "Entregado"]:
                raise ValueError(
                    "No puedes inspeccionar un vehículo en tránsito o entregado."
                )

            carroceria_ok = request.form.get("carroceria_ok") == "on"
            lunas_ok = request.form.get("lunas_ok") == "on"
            neumaticos_ok = request.form.get("neumaticos_ok") == "on"
            accesorios_ok = request.form.get("accesorios_ok") == "on"

            combustible = convertir_decimal(
                request.form.get("nivel_combustible", "0"),
                "nivel de combustible"
            )

            if combustible < 0 or combustible > 100:
                raise ValueError(
                    "El nivel de combustible debe estar entre 0 y 100."
                )

            observaciones = request.form.get(
                "observaciones", ""
            ).strip()

            danos = request.form.get(
                "danos_detectados", ""
            ).strip()

            aprobado = all([
                carroceria_ok,
                lunas_ok,
                neumaticos_ok,
                accesorios_ok
            ])

            dictamen = (
                "Aprobado PDI"
                if aprobado
                else "Observado"
            )

            foto_url = guardar_foto(
                request.files.get("foto"),
                app.config["UPLOAD_LOCAL"]
            )

            inspeccion = InspeccionPDI(
                vehiculo_id=vehiculo.id,
                foto_url=foto_url,
                inspector=request.form.get(
                    "inspector", ""
                ).strip(),
                carroceria_ok=carroceria_ok,
                lunas_ok=lunas_ok,
                neumaticos_ok=neumaticos_ok,
                accesorios_ok=accesorios_ok,
                nivel_combustible=combustible,
                observaciones=observaciones,
                danos_detectados=danos,
                dictamen=dictamen
            )

            if not inspeccion.inspector:
                raise ValueError("Debes indicar el nombre del inspector.")

            db.session.add(inspeccion)

            if dictamen == "Aprobado PDI":

                vehiculo.estado = "Listo para Despacho"

            else:

                vehiculo.estado = "En Taller PDI"

            db.session.commit()

            flash(
                f"Inspección registrada. Dictamen: {dictamen}.",
                "success" if aprobado else "warning"
            )

        except (ValueError, TypeError) as error:

            db.session.rollback()
            flash(str(error), "danger")

        except Exception:

            db.session.rollback()
            flash("No se pudo registrar la inspección PDI.", "danger")

        return redirect(url_for("pdi"))

    vehiculos_pendientes = VehiculoVIN.query.filter(
        VehiculoVIN.estado.in_([
            "En Puerto Callao",
            "En Patio Lurín",
            "En Taller PDI"
        ])
    ).order_by(
        VehiculoVIN.id.desc()
    ).all()

    inspecciones = InspeccionPDI.query.options(
        joinedload(InspeccionPDI.vehiculo)
    ).order_by(
        InspeccionPDI.fecha_inspeccion.desc()
    ).all()

    return render_template(
        "inspeccion_pdi.html",
        vehiculos=vehiculos_pendientes,
        inspecciones=inspecciones,
        dictamenes=DICTAMENES_PDI
    )


# ============================================================
# 8. MÓDULO DESPACHOS Y HOJAS DE RUTA TMS
# ============================================================

@app.route("/despachos", methods=["GET", "POST"])
def despachos():

    if request.method == "POST":

        redirigir_a = None

        try:

            accion = request.form.get("accion", "crear")

            if accion == "crear":

                ciguena = db.session.get(
                    Ciguenia,
                    int(request.form.get("ciguena_id"))
                )

                conductor = db.session.get(
                    Conductor,
                    int(request.form.get("conductor_id"))
                )

                cliente = db.session.get(
                    Cliente,
                    int(request.form.get("cliente_id"))
                )

                if not ciguena or not conductor or not cliente:
                    raise ValueError(
                        "Selecciona una cigüeña, conductor y cliente válidos."
                    )

                if ciguena.estado_operativo != "Disponible":
                    raise ValueError("La cigüeña no está disponible.")

                if conductor.estado != "Disponible":
                    raise ValueError("El conductor no está disponible.")

                if obtener_despacho_activo(ciguena.id):
                    raise ValueError(
                        "La cigüeña ya tiene un despacho activo."
                    )

                if obtener_despacho_activo_conductor(conductor.id):
                    raise ValueError(
                        "El conductor ya tiene un despacho activo."
                    )

                if ciguena.vencimiento_revision_tecnica < date.today():
                    raise ValueError(
                        "La revisión técnica de la cigüeña está vencida."
                    )

                numero_grt = request.form.get(
                    "numero_grt", ""
                ).strip().upper()

                if not numero_grt:
                    raise ValueError("El número de GRT es obligatorio.")

                if Despacho.query.filter_by(
                    numero_grt=numero_grt
                ).first():
                    raise ValueError("El número de GRT ya existe.")

                origen = request.form.get("origen", "").strip()
                destino = request.form.get("destino", "").strip()

                if not origen or not destino:
                    raise ValueError("Debes ingresar origen y destino.")

                if origen == destino:
                    raise ValueError("El origen y destino deben ser diferentes.")

                vin_ids = request.form.getlist("vehiculos_ids")

                if not vin_ids:
                    raise ValueError(
                        "Debes seleccionar al menos un vehículo."
                    )

                if len(vin_ids) != len(set(vin_ids)):
                    raise ValueError("Hay vehículos duplicados en la selección.")

                if len(vin_ids) > ciguena.capacidad_maxima:
                    raise ValueError(
                        f"La cigüeña solo tiene capacidad para "
                        f"{ciguena.capacidad_maxima} vehículos."
                    )

                vehiculos_seleccionados = []

                for vin_id in vin_ids:

                    vehiculo = db.session.get(
                        VehiculoVIN,
                        int(vin_id)
                    )

                    if not vehiculo:
                        raise ValueError("Uno de los vehículos no existe.")

                    if vehiculo.cliente_id != cliente.id:
                        raise ValueError(
                            "Todos los VIN deben pertenecer al cliente seleccionado."
                        )

                    if vehiculo.estado != "Listo para Despacho":
                        raise ValueError(
                            f"El VIN {vehiculo.vin} no está listo para despacho."
                        )

                    if not vehiculo_tiene_pdi_aprobado(vehiculo):
                        raise ValueError(
                            f"El VIN {vehiculo.vin} no tiene un PDI aprobado vigente."
                        )

                    if vehiculo.despachos:
                        if any(
                            d.estado == "En Curso"
                            for d in vehiculo.despachos
                        ):
                            raise ValueError(
                                f"El VIN {vehiculo.vin} ya está asignado a un despacho activo."
                            )

                    vehiculos_seleccionados.append(vehiculo)

                eta = convertir_fecha_hora(
                    request.form.get("fecha_estimada_entrega")
                )

                if eta is None:
                    raise ValueError(
                        "Ingresa la fecha y hora estimada de entrega (ETA)."
                    )

                if eta <= datetime.now():
                    raise ValueError(
                        "La ETA debe ser posterior a la fecha y hora actual."
                    )

                tarifa = convertir_decimal(
                    request.form.get("tarifa_por_vehiculo", "0"),
                    "tarifa por vehículo"
                )

                distancia = convertir_decimal(
                    request.form.get("distancia_km", "0"),
                    "distancia"
                )

                if tarifa <= 0:
                    raise ValueError("El flete por vehículo debe ser mayor que cero.")

                if distancia < 0:
                    raise ValueError("La distancia no puede ser negativa.")

                flete_total = tarifa * len(vehiculos_seleccionados)

                despacho = Despacho(
                    numero_grt=numero_grt,
                    ciguena_id=ciguena.id,
                    conductor_id=conductor.id,
                    cliente_id=cliente.id,
                    origen=origen,
                    destino=destino,
                    distancia_km=distancia,
                    fecha_estimada_entrega=eta,
                    tarifa_por_vehiculo=tarifa,
                    flete_total=flete_total,
                    estado="En Curso",
                    observaciones=request.form.get(
                        "observaciones", ""
                    ).strip()
                )

                despacho.vehiculos = vehiculos_seleccionados

                agregar_evento(
                    despacho,
                    "Despacho confirmado",
                    f"Salida hacia {destino} con "
                    f"{len(vehiculos_seleccionados)} vehículo(s).",
                    origen
                )

                for vehiculo in vehiculos_seleccionados:
                    vehiculo.estado = "En Tránsito"
                    vehiculo.ubicacion_patio = None

                ciguena.estado_operativo = "En Ruta"
                conductor.estado = "En Ruta"

                db.session.add(despacho)
                db.session.commit()

                flash(
                    f"Despacho {numero_grt} confirmado. "
                    f"Flete total: S/ {flete_total:,.2f}",
                    "success"
                )

            elif accion == "entregar":

                despacho = db.session.get(
                    Despacho,
                    int(request.form.get("despacho_id"))
                )

                if not despacho:
                    raise ValueError("No se encontró el despacho.")

                if despacho.estado != "En Curso":
                    raise ValueError("El despacho ya no está en curso.")

                if not despacho.vehiculos:
                    raise ValueError("El despacho no tiene vehículos asignados.")

                for vehiculo in despacho.vehiculos:

                    vehiculo.estado = "Entregado"
                    vehiculo.ubicacion_patio = None

                despacho.estado = "Entregado"
                despacho.fecha_entrega = datetime.now()

                plazo = despacho.estado_plazo

                if plazo == "Con retraso":
                    detalle_plazo = (
                        f"Entregado con retraso de "
                        f"{filtro_duracion(despacho.retraso)}."
                    )
                elif plazo == "A tiempo":
                    detalle_plazo = "Entregado dentro del plazo (ETA)."
                else:
                    detalle_plazo = "Entrega confirmada (despacho sin ETA)."

                agregar_evento(
                    despacho,
                    "Entrega confirmada",
                    detalle_plazo,
                    despacho.destino
                )

                ciguena = despacho.ciguena
                conductor = despacho.conductor

                if not obtener_despacho_activo(
                    ciguena.id
                ) or obtener_despacho_activo(
                    ciguena.id
                ).id == despacho.id:

                    ciguena.estado_operativo = "Disponible"

                if not obtener_despacho_activo_conductor(
                    conductor.id
                ) or obtener_despacho_activo_conductor(
                    conductor.id
                ).id == despacho.id:

                    conductor.estado = "Disponible"

                db.session.commit()

                flash(
                    f"Entrega del despacho {despacho.numero_grt} confirmada. "
                    "VIN actualizados y recursos liberados.",
                    "success"
                )

            elif accion == "evento":

                despacho_id = int(request.form.get("despacho_id"))

                redirigir_a = url_for(
                    "detalle_despacho", despacho_id=despacho_id
                )

                despacho = db.session.get(Despacho, despacho_id)

                if not despacho:
                    raise ValueError("No se encontró el despacho.")

                if despacho.estado != "En Curso":
                    raise ValueError(
                        "Solo se registran eventos en despachos en curso."
                    )

                tipo = request.form.get("tipo", "")

                if tipo not in TIPOS_EVENTO_MANUAL:
                    raise ValueError("Tipo de evento no válido.")

                descripcion = request.form.get("descripcion", "").strip()
                ubicacion = request.form.get("ubicacion", "").strip()

                if len(descripcion) > 300:
                    raise ValueError("La descripción admite hasta 300 caracteres.")

                if len(ubicacion) > 120:
                    raise ValueError("La ubicación admite hasta 120 caracteres.")

                if tipo == "Incidencia" and not descripcion:
                    raise ValueError("Describe la incidencia.")

                if tipo != "Incidencia" and not (ubicacion or descripcion):
                    raise ValueError("Indica la ubicación o una descripción.")

                agregar_evento(despacho, tipo, descripcion, ubicacion)
                db.session.commit()

                flash(
                    f"Evento «{tipo}» registrado en {despacho.numero_grt}.",
                    "success"
                )

            elif accion == "eliminar":

                raise ValueError(
                    "Los despachos no se eliminan para conservar la trazabilidad."
                )

            else:

                raise ValueError("Acción no reconocida.")

        except (ValueError, TypeError) as error:

            db.session.rollback()
            flash(str(error), "danger")

        except Exception:

            db.session.rollback()
            flash("No se pudo procesar el despacho.", "danger")

        return redirect(redirigir_a or url_for("despachos"))

    lista_despachos = Despacho.query.options(
        joinedload(Despacho.ciguena),
        joinedload(Despacho.conductor),
        joinedload(Despacho.cliente),
        joinedload(Despacho.vehiculos),
        joinedload(Despacho.gastos)
    ).order_by(
        Despacho.fecha_despacho.desc()
    ).all()

    vehiculos_disponibles = VehiculoVIN.query.filter_by(
        estado="Listo para Despacho"
    ).all()

    for vehiculo in vehiculos_disponibles:
        vehiculo.pdi_aprobado = vehiculo_tiene_pdi_aprobado(vehiculo)

    vehiculos_disponibles = [
        v for v in vehiculos_disponibles if v.pdi_aprobado
    ]

    return render_template(
        "despachos.html",
        despachos=lista_despachos,
        ciguenas=Ciguenia.query.filter_by(
            estado_operativo="Disponible"
        ).all(),
        conductores=Conductor.query.filter_by(
            estado="Disponible"
        ).all(),
        clientes=Cliente.query.order_by(
            Cliente.razon_social
        ).all(),
        vehiculos_disponibles=vehiculos_disponibles
    )


# ============================================================
# 9. CONDUCTORES, CLIENTES Y GASTOS OPERATIVOS
# ============================================================

@app.route("/conductores-clientes-gastos", methods=["GET", "POST"])
def conductores_clientes_gastos():

    if request.method == "POST":

        try:

            accion = request.form.get("accion")

            # ------------------------------------------------
            # CREAR CONDUCTOR
            # ------------------------------------------------

            if accion == "crear_conductor":

                dni = request.form.get("dni", "").strip()
                licencia = request.form.get("licencia", "").strip().upper()

                if len(dni) != 8 or not dni.isdigit():
                    raise ValueError("El DNI debe tener 8 dígitos.")

                if Conductor.query.filter_by(dni=dni).first():
                    raise ValueError("El DNI ya está registrado.")

                if Conductor.query.filter_by(licencia=licencia).first():
                    raise ValueError("La licencia ya está registrada.")

                if request.form.get(
                    "categoria_licencia"
                ) != "A-IIIc":
                    raise ValueError(
                        "Para este prototipo se requiere licencia A-IIIc."
                    )

                conductor = Conductor(
                    nombres=request.form.get("nombres", "").strip(),
                    apellidos=request.form.get("apellidos", "").strip(),
                    dni=dni,
                    licencia=licencia,
                    categoria_licencia="A-IIIc",
                    telefono=request.form.get("telefono", "").strip(),
                    correo=request.form.get("correo", "").strip(),
                    estado="Disponible"
                )

                if not conductor.nombres or not conductor.apellidos:
                    raise ValueError("Los nombres y apellidos son obligatorios.")

                db.session.add(conductor)

                flash("Conductor registrado correctamente.", "success")

            # ------------------------------------------------
            # CAMBIAR ESTADO DEL CONDUCTOR
            # ------------------------------------------------

            elif accion == "estado_conductor":

                conductor = db.session.get(
                    Conductor,
                    int(request.form.get("id"))
                )

                if not conductor:
                    raise ValueError("No se encontró el conductor.")

                estado = request.form.get("estado")

                if estado not in ESTADOS_CONDUCTOR:
                    raise ValueError("Estado de conductor no válido.")

                if obtener_despacho_activo_conductor(conductor.id):
                    raise ValueError(
                        "No puedes modificar el estado de un conductor en ruta."
                    )

                conductor.estado = estado

                flash("Estado del conductor actualizado.", "success")

            # ------------------------------------------------
            # ELIMINAR CONDUCTOR
            # ------------------------------------------------

            elif accion == "eliminar_conductor":

                conductor = db.session.get(
                    Conductor,
                    int(request.form.get("id"))
                )

                if not conductor:
                    raise ValueError("No se encontró el conductor.")

                if conductor.despachos:
                    raise ValueError(
                        "No puedes eliminar un conductor con historial de despachos."
                    )

                db.session.delete(conductor)

                flash("Conductor eliminado correctamente.", "success")

            # ------------------------------------------------
            # CREAR CLIENTE
            # ------------------------------------------------

            elif accion == "crear_cliente":

                ruc = request.form.get("ruc", "").strip()

                if len(ruc) != 11 or not ruc.isdigit():
                    raise ValueError("El RUC debe contener 11 dígitos.")

                if Cliente.query.filter_by(ruc=ruc).first():
                    raise ValueError("El RUC ya está registrado.")

                cliente = Cliente(
                    razon_social=request.form.get(
                        "razon_social", ""
                    ).strip(),
                    ruc=ruc,
                    marca=request.form.get("marca", "").strip(),
                    contacto=request.form.get("contacto", "").strip(),
                    telefono=request.form.get("telefono", "").strip(),
                    correo=request.form.get("correo", "").strip(),
                    direccion=request.form.get("direccion", "").strip(),
                    estado="Activo"
                )

                if not cliente.razon_social or not cliente.marca:
                    raise ValueError(
                        "La razón social y marca son obligatorias."
                    )

                db.session.add(cliente)

                flash("Cliente registrado correctamente.", "success")

            # ------------------------------------------------
            # ELIMINAR CLIENTE
            # ------------------------------------------------

            elif accion == "eliminar_cliente":

                cliente = db.session.get(
                    Cliente,
                    int(request.form.get("id"))
                )

                if not cliente:
                    raise ValueError("No se encontró el cliente.")

                if cliente.vehiculos or cliente.despachos:
                    raise ValueError(
                        "No puedes eliminar un cliente con operaciones registradas."
                    )

                db.session.delete(cliente)

                flash("Cliente eliminado correctamente.", "success")

            # ------------------------------------------------
            # REGISTRAR GASTO OPERATIVO
            # ------------------------------------------------

            elif accion == "crear_gasto":

                despacho = db.session.get(
                    Despacho,
                    int(request.form.get("despacho_id"))
                )

                if not despacho:
                    raise ValueError("Selecciona un despacho válido.")

                categoria = request.form.get("categoria")

                if categoria not in CATEGORIAS_GASTO:
                    raise ValueError("Categoría de gasto no válida.")

                monto = convertir_decimal(
                    request.form.get("monto", "0"),
                    "monto"
                )

                if monto <= 0:
                    raise ValueError("El gasto debe ser mayor que cero.")

                gasto = GastoOperativo(
                    despacho_id=despacho.id,
                    categoria=categoria,
                    descripcion=request.form.get(
                        "descripcion", ""
                    ).strip(),
                    monto=monto,
                    fecha_gasto=convertir_fecha(
                        request.form.get("fecha_gasto")
                    ),
                    comprobante=request.form.get(
                        "comprobante", ""
                    ).strip()
                )

                db.session.add(gasto)

                flash("Gasto operativo registrado correctamente.", "success")

            # ------------------------------------------------
            # ELIMINAR GASTO
            # ------------------------------------------------

            elif accion == "eliminar_gasto":

                gasto = db.session.get(
                    GastoOperativo,
                    int(request.form.get("id"))
                )

                if not gasto:
                    raise ValueError("No se encontró el gasto.")

                if (
                    gasto.despacho.estado == "Entregado"
                    and g.usuario.rol != "admin"
                ):
                    raise ValueError(
                        "Solo un administrador puede eliminar gastos de "
                        "despachos entregados (altera la rentabilidad histórica)."
                    )

                db.session.delete(gasto)

                flash("Gasto eliminado correctamente.", "success")

            else:

                raise ValueError("Acción no reconocida.")

            db.session.commit()

        except (ValueError, TypeError) as error:

            db.session.rollback()
            flash(str(error), "danger")

        except Exception:

            db.session.rollback()
            flash("No se pudo procesar la operación.", "danger")

        return redirect(url_for("conductores_clientes_gastos"))

    lista_conductores = Conductor.query.order_by(
        Conductor.id.desc()
    ).all()

    lista_clientes = Cliente.query.order_by(
        Cliente.razon_social
    ).all()

    lista_gastos = GastoOperativo.query.options(
        joinedload(GastoOperativo.despacho)
    ).order_by(
        GastoOperativo.fecha_gasto.desc()
    ).all()

    lista_despachos = Despacho.query.order_by(
        Despacho.fecha_despacho.desc()
    ).all()

    return render_template(
        "conductores_clientes_gastos.html",
        conductores=lista_conductores,
        clientes=lista_clientes,
        gastos=lista_gastos,
        despachos=lista_despachos,
        estados_conductor=ESTADOS_CONDUCTOR,
        categorias_gasto=CATEGORIAS_GASTO
    )


# ============================================================
# 10. REPORTES GERENCIALES
# ============================================================


def aplicar_filtros_reporte(consulta):
    """
    Filtros compartidos por la pantalla de reportes y la exportación a Excel.
    La fecha final es INCLUSIVA: se compara contra el día siguiente a las 00:00
    (antes se comparaba contra las 00:00 del mismo día y se perdían los
    despachos de ese día).
    """

    fecha_inicio = request.args.get("fecha_inicio", "").strip()
    fecha_fin = request.args.get("fecha_fin", "").strip()
    cliente_id = request.args.get("cliente_id", "").strip()

    if fecha_inicio:
        try:
            fecha = datetime.strptime(fecha_inicio, "%Y-%m-%d")
            consulta = consulta.filter(Despacho.fecha_despacho >= fecha)
        except ValueError:
            flash("La fecha inicial no es válida.", "warning")
            fecha_inicio = ""

    if fecha_fin:
        try:
            fecha = datetime.strptime(fecha_fin, "%Y-%m-%d") + timedelta(days=1)
            consulta = consulta.filter(Despacho.fecha_despacho < fecha)
        except ValueError:
            flash("La fecha final no es válida.", "warning")
            fecha_fin = ""

    if cliente_id:
        try:
            consulta = consulta.filter(Despacho.cliente_id == int(cliente_id))
        except ValueError:
            flash("El cliente seleccionado no es válido.", "warning")
            cliente_id = ""

    return consulta, fecha_inicio, fecha_fin, cliente_id


@app.route("/reportes")
def reportes():

    consulta, fecha_inicio, fecha_fin, cliente_id = aplicar_filtros_reporte(
        Despacho.query.options(joinedload(Despacho.cliente))
    )

    despachos = consulta.order_by(
        Despacho.fecha_despacho.desc()
    ).all()

    clientes = Cliente.query.order_by(
        Cliente.razon_social.asc()
    ).all()

    gastos_categoria = {}

    for despacho in despachos:
        for gasto in despacho.gastos:
            categoria = gasto.categoria or "Sin categoría"
            gastos_categoria[categoria] = (
                gastos_categoria.get(categoria, Decimal("0"))
                + (gasto.monto or Decimal("0"))
            )

    gastos_categoria = sorted(
        gastos_categoria.items(),
        key=lambda x: x[1],
        reverse=True
    )

    ingresos_totales = sum(
        (d.flete_total or Decimal("0") for d in despachos),
        Decimal("0")
    )

    gastos_totales = sum(
        (d.total_gastos or Decimal("0") for d in despachos),
        Decimal("0")
    )

    utilidad_total = ingresos_totales - gastos_totales

    margen_rentabilidad = (
        utilidad_total / ingresos_totales * 100
        if ingresos_totales > 0
        else Decimal("0")
    )

    total_entregados = sum(
        1 for d in despachos if d.estado == "Entregado"
    )

    total_en_curso = sum(
        1 for d in despachos if d.estado == "En Curso"
    )

    return render_template(
        "reportes.html",
        despachos=despachos,
        clientes=clientes,
        gastos_categoria=gastos_categoria,
        ingresos_totales=ingresos_totales,
        gastos_totales=gastos_totales,
        utilidad_total=utilidad_total,
        margen_rentabilidad=margen_rentabilidad,
        total_entregados=total_entregados,
        total_en_curso=total_en_curso,
        fecha_inicio=fecha_inicio,
        fecha_fin=fecha_fin,
        cliente_id=cliente_id
    )


# ============================================================
# 11. RUTA PARA CONSULTAR DETALLE DE UN DESPACHO
# ============================================================

@app.route("/despacho/<int:despacho_id>")
def detalle_despacho(despacho_id):

    despacho = Despacho.query.options(
        joinedload(Despacho.ciguena),
        joinedload(Despacho.conductor),
        joinedload(Despacho.cliente),
        joinedload(Despacho.vehiculos),
        joinedload(Despacho.gastos),
        selectinload(Despacho.eventos)
    ).filter_by(
        id=despacho_id
    ).first_or_404()

    return render_template(
        "detalle_despacho.html",
        despacho=despacho
    )
    


# ============================================================
# MAPA DE SEGUIMIENTO (ruta origen -> destino y posición del camión)
# ============================================================

import unicodedata

LURIN = (-12.2747, -76.8697)

CIUDADES_PE = {
    "lurin": LURIN, "callao": (-12.0566, -77.1181), "lima": (-12.0464, -77.0428),
    "arequipa": (-16.4090, -71.5375), "trujillo": (-8.1116, -79.0288),
    "cusco": (-13.5319, -71.9675), "huancayo": (-12.0651, -75.2049),
    "piura": (-5.1945, -80.6328), "chiclayo": (-6.7714, -79.8409),
    "ica": (-14.0678, -75.7286), "tacna": (-18.0066, -70.2463),
    "ayacucho": (-13.1631, -74.2236), "cajamarca": (-7.1638, -78.5003),
    "pucallpa": (-8.3791, -74.5539), "tarapoto": (-6.4887, -76.3600),
    "juliaca": (-15.4999, -70.1333), "puno": (-15.8402, -70.0219),
    "chimbote": (-9.0745, -78.5936), "huaraz": (-9.5278, -77.5278),
    "moquegua": (-17.1956, -70.9358), "ilo": (-17.6394, -71.3375),
    "tumbes": (-3.5669, -80.4515), "huacho": (-11.1067, -77.6050),
    "cañete": (-13.0780, -76.3870), "canete": (-13.0780, -76.3870),
    "nazca": (-14.8300, -74.9400), "pisco": (-13.7100, -76.2050),
}


def _sin_tildes(txt):
    return "".join(
        c for c in unicodedata.normalize("NFD", (txt or "").lower())
        if unicodedata.category(c) != "Mn"
    )


def _coord_por_nombre(nombre):
    t = _sin_tildes(nombre)
    for ciudad, coord in CIUDADES_PE.items():
        if ciudad in t:
            return coord
    return None


def coordenadas_despacho(d):
    """(origen, destino) como (lat, lng); destino None si no se reconoce la ciudad."""
    o = (d.origen_lat, d.origen_lng) if d.origen_lat is not None and d.origen_lng is not None \
        else (_coord_por_nombre(d.origen) or LURIN)
    t = (d.destino_lat, d.destino_lng) if d.destino_lat is not None and d.destino_lng is not None \
        else _coord_por_nombre(d.destino)
    return o, t


def fraccion_recorrida(d):
    """Avance estimado 0..1 según el tiempo transcurrido frente a la ETA."""
    if d.estado != "En Curso":
        return 1.0
    if not d.fecha_despacho or not d.fecha_estimada_entrega:
        return 0.0
    total = (d.fecha_estimada_entrega - d.fecha_despacho).total_seconds()
    if total <= 0:
        return 0.0
    avance = (datetime.now() - d.fecha_despacho).total_seconds() / total
    return max(0.0, min(0.97, avance))


def datos_mapa(d):
    origen, destino = coordenadas_despacho(d)
    ultima = d.posiciones[-1] if d.posiciones else None
    historial = [[p.lat, p.lng] for p in d.posiciones[-300:]]
    return {
        "id": d.id,
        "grt": d.numero_grt,
        "estado": d.estado,
        "plazo": d.estado_plazo,
        "placa": d.ciguena.placa_tracto if d.ciguena else "",
        "conductor": f"{d.conductor.nombres} {d.conductor.apellidos}" if d.conductor else "",
        "origen": {"nombre": d.origen, "lat": origen[0], "lng": origen[1]},
        "destino": ({"nombre": d.destino, "lat": destino[0], "lng": destino[1]}
                    if destino else None),
        "eta": d.fecha_estimada_entrega.strftime("%d/%m/%Y %H:%M") if d.fecha_estimada_entrega else None,
        "fraccion": round(fraccion_recorrida(d), 4),
        "posicion": ({
            "lat": ultima.lat, "lng": ultima.lng,
            "velocidad": ultima.velocidad_kmh,
            "fecha": ultima.fecha.strftime("%d/%m/%Y %H:%M:%S"),
            "fuente": ultima.fuente or "gps",
        } if ultima else None),
        "historial": historial,
    }


NOMBRES_CIUDAD = {"lurin": "Patio Lurín", "canete": "Cañete", "huacho": "Huacho"}


@app.route("/simulacion")
def simulacion():
    """Simulador de viaje: no escribe en la base de datos."""
    vistos, ciudades = set(), []
    for clave, (lat, lng) in CIUDADES_PE.items():
        if clave == "cañete" or (lat, lng) in vistos:
            continue
        vistos.add((lat, lng))
        ciudades.append({
            "clave": clave,
            "nombre": NOMBRES_CIUDAD.get(clave, clave.title()),
            "lat": lat, "lng": lng,
        })
    ciudades.sort(key=lambda c: c["nombre"])

    # Despachos en curso para precargar origen, destino, placa y conductor
    precarga = []
    for d in Despacho.query.options(
        joinedload(Despacho.ciguena), joinedload(Despacho.conductor),
        selectinload(Despacho.vehiculos)
    ).filter_by(estado="En Curso").all():
        o = _coord_por_nombre(d.origen) and next(
            (c["clave"] for c in ciudades if (c["lat"], c["lng"]) == _coord_por_nombre(d.origen)), "lurin")
        t = _coord_por_nombre(d.destino)
        t = next((c["clave"] for c in ciudades if t and (c["lat"], c["lng"]) == t), None)
        precarga.append({
            "etiqueta": f"{d.numero_grt} · {d.destino}",
            "origen": o or "lurin", "destino": t,
            "placa": d.ciguena.placa_tracto, "vehiculos": len(d.vehiculos) or 1,
            "conductor": f"{d.conductor.nombres} {d.conductor.apellidos}",
        })

    return render_template("simulacion.html", ciudades=ciudades, precarga=precarga)


@app.route("/api/despacho/<int:despacho_id>/mapa")
def api_mapa_despacho(despacho_id):
    d = Despacho.query.options(
        joinedload(Despacho.ciguena), joinedload(Despacho.conductor),
        selectinload(Despacho.posiciones)
    ).filter_by(id=despacho_id).first_or_404()
    return jsonify(datos_mapa(d))


@app.route("/api/mapa/en-curso")
def api_mapa_en_curso():
    ds = Despacho.query.options(
        joinedload(Despacho.ciguena), joinedload(Despacho.conductor),
        selectinload(Despacho.posiciones)
    ).filter_by(estado="En Curso").all()
    return jsonify([datos_mapa(d) for d in ds])


@app.route("/api/despacho/<int:despacho_id>/posicion", methods=["POST"])
def api_posicion(despacho_id):
    """Recibe la posición GPS (desde el celular del conductor/operador)."""
    d = db.session.get(Despacho, despacho_id)
    if d is None:
        abort(404)
    if d.estado != "En Curso":
        return jsonify({"ok": False, "error": "El despacho ya no está en curso."}), 409

    datos = request.get_json(silent=True) or {}
    try:
        lat = float(datos["lat"])
        lng = float(datos["lng"])
        vel = datos.get("velocidad")
        vel = float(vel) * 3.6 if vel is not None else None  # m/s -> km/h
    except (KeyError, TypeError, ValueError):
        return jsonify({"ok": False, "error": "Coordenadas inválidas."}), 400

    # Rango válido y dentro del área razonable de operación (Perú y alrededores)
    if not (-20 <= lat <= 1 and -85 <= lng <= -66):
        return jsonify({"ok": False, "error": "Posición fuera del área de operación."}), 400

    db.session.add(PosicionGPS(despacho_id=d.id, lat=lat, lng=lng, velocidad_kmh=vel))
    db.session.commit()
    return jsonify({"ok": True})


# ============================================================
# EXPORTACIÓN DE REPORTES A EXCEL
# ============================================================

@app.route("/reportes/exportar-excel")
def exportar_reportes_excel():

    consulta, _, _, _ = aplicar_filtros_reporte(
        Despacho.query.options(
            joinedload(Despacho.cliente),
            joinedload(Despacho.ciguena),
            joinedload(Despacho.conductor),
            joinedload(Despacho.vehiculos),
            joinedload(Despacho.gastos)
        )
    )

    despachos = consulta.order_by(
        Despacho.fecha_despacho.desc()
    ).all()

    # Solo los gastos de los despachos filtrados
    gastos = sorted(
        [g for d in despachos for g in d.gastos],
        key=lambda g: g.fecha_gasto,
        reverse=True
    )

    libro = Workbook()

    # --------------------------------------------------------
    # HOJA 1: RESUMEN GERENCIAL
    # --------------------------------------------------------

    hoja = libro.active
    hoja.title = "Resumen"

    ingresos = sum(
        (d.flete_total or Decimal("0") for d in despachos),
        Decimal("0")
    )

    total_gastos = sum(
        (g.monto or Decimal("0") for g in gastos),
        Decimal("0")
    )

    utilidad = ingresos - total_gastos

    margen = (
        float(utilidad / ingresos * 100)
        if ingresos > 0 else 0
    )

    resumen = [
        ["EVERTRAN CLOUD - REPORTE GERENCIAL"],
        ["Indicador", "Resultado"],
        ["Despachos registrados", len(despachos)],
        ["Ingresos por fletes (S/)", float(ingresos)],
        ["Gastos operativos (S/)", float(total_gastos)],
        ["Utilidad acumulada (S/)", float(utilidad)],
        ["Margen de rentabilidad (%)", margen],
        ["Entregados", sum(1 for d in despachos if d.estado == "Entregado")],
        ["En curso", sum(1 for d in despachos if d.estado == "En Curso")]
    ]

    for fila in resumen:
        hoja.append(fila)

    # --------------------------------------------------------
    # HOJA 2: DESPACHOS
    # --------------------------------------------------------

    ws_despachos = libro.create_sheet("Despachos")

    ws_despachos.append([
        "Número GRT",
        "Fecha despacho",
        "Cliente",
        "RUC",
        "Origen",
        "Destino",
        "Cigüeña",
        "Conductor",
        "Cantidad vehículos",
        "Estado",
        "Flete total (S/)",
        "Gastos (S/)",
        "Utilidad (S/)",
        "Margen (%)",
        "Fecha entrega"
    ])

    for d in despachos:

        flete = d.flete_total or Decimal("0")
        gastos_d = d.total_gastos or Decimal("0")
        rentabilidad = d.rentabilidad or Decimal("0")

        margen_d = (
            float(rentabilidad / flete * 100)
            if flete > 0 else 0
        )

        ws_despachos.append([
            d.numero_grt,
            d.fecha_despacho,
            d.cliente.razon_social,
            d.cliente.ruc,
            d.origen,
            d.destino,
            d.ciguena.placa_tracto,
            d.conductor.nombre_completo,
            d.cantidad_vehiculos,
            d.estado,
            float(flete),
            float(gastos_d),
            float(rentabilidad),
            margen_d,
            d.fecha_entrega
        ])

    # --------------------------------------------------------
    # HOJA 3: GASTOS OPERATIVOS
    # --------------------------------------------------------

    ws_gastos = libro.create_sheet("Gastos")

    ws_gastos.append([
        "Número GRT",
        "Fecha",
        "Categoría",
        "Descripción",
        "Comprobante",
        "Monto (S/)"
    ])

    for g in gastos:
        ws_gastos.append([
            g.despacho.numero_grt if g.despacho else "",
            g.fecha_gasto,
            g.categoria,
            g.descripcion,
            g.comprobante,
            float(g.monto or 0)
        ])

    # --------------------------------------------------------
    # HOJA 4: VEHÍCULOS POR DESPACHO
    # --------------------------------------------------------

    ws_vehiculos = libro.create_sheet("Vehículos")

    ws_vehiculos.append([
        "Número GRT",
        "VIN",
        "Marca",
        "Modelo",
        "Año",
        "Color",
        "Estado"
    ])

    for d in despachos:
        for v in d.vehiculos:
            ws_vehiculos.append([
                d.numero_grt,
                v.vin,
                v.marca,
                v.modelo,
                v.anio,
                v.color,
                v.estado
            ])

    # --------------------------------------------------------
    # FORMATO PROFESIONAL
    # --------------------------------------------------------

    for ws in libro.worksheets:

        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions

        for celda in ws[1]:
            celda.font = Font(
                bold=True,
                color="FFFFFF",
                size=11
            )
            celda.fill = PatternFill(
                fill_type="solid",
                fgColor="1E3A8A"
            )
            celda.alignment = Alignment(
                horizontal="center",
                vertical="center"
            )

        for columna in ws.columns:
            letra = get_column_letter(columna[0].column)

            longitud = max(
                len(str(c.value)) if c.value is not None else 0
                for c in columna
            )

            ws.column_dimensions[letra].width = min(
                max(longitud + 3, 14),
                35
            )

        ws.sheet_view.showGridLines = False

    # Formato numérico de importes
    for ws, columnas in [
        (ws_despachos, [11, 12, 13]),
        (ws_gastos, [6])
    ]:
        for columna in columnas:
            for fila in range(2, ws.max_row + 1):
                ws.cell(fila, columna).number_format = '"S/" #,##0.00'

    for fila in range(2, ws_despachos.max_row + 1):
        ws_despachos.cell(fila, 14).number_format = '0.00"%"'

    for fila in range(2, hoja.max_row + 1):
        hoja.cell(fila, 2).number_format = '#,##0.00'

    # --------------------------------------------------------
    # GENERAR ARCHIVO DESCARGABLE
    # --------------------------------------------------------

    archivo = BytesIO()
    libro.save(archivo)
    archivo.seek(0)

    return send_file(
        archivo,
        as_attachment=True,
        download_name="EVERTRAN_CLOUD_Reporte_Gerencial.xlsx",
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )

# ============================================================
# 11B. GUÍA DE REMISIÓN / HOJA DE RUTA EN PDF
# ============================================================

@app.route("/despacho/<int:despacho_id>/grt.pdf")
def grt_pdf(despacho_id):

    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import cm
    from reportlab.platypus import (
        SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
    )

    despacho = Despacho.query.options(
        joinedload(Despacho.ciguena),
        joinedload(Despacho.conductor),
        joinedload(Despacho.cliente),
        joinedload(Despacho.vehiculos),
        joinedload(Despacho.gastos)
    ).filter_by(id=despacho_id).first_or_404()

    estilos = getSampleStyleSheet()
    azul = colors.HexColor("#1E3A8A")

    buffer = BytesIO()

    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=2 * cm,
        rightMargin=2 * cm,
        topMargin=1.8 * cm,
        bottomMargin=1.8 * cm,
        title=f"GRT {despacho.numero_grt}"
    )

    def tabla(datos, anchos, cabecera=False):
        t = Table(datos, colWidths=anchos)
        estilo = [
            ("FONTSIZE", (0, 0), (-1, -1), 9),
            ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#cbd5e1")),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("TOPPADDING", (0, 0), (-1, -1), 5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ]
        if cabecera:
            estilo += [
                ("BACKGROUND", (0, 0), (-1, 0), azul),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ]
        else:
            estilo += [
                ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#f1f5f9")),
                ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
                ("BACKGROUND", (2, 0), (2, -1), colors.HexColor("#f1f5f9")),
                ("FONTNAME", (2, 0), (2, -1), "Helvetica-Bold"),
            ]
        t.setStyle(TableStyle(estilo))
        return t

    elementos = [
        Paragraph("EVERTRAN CLOUD", estilos["Title"]),
        Paragraph(
            f"Guía de Remisión Transportista — <b>{despacho.numero_grt}</b>",
            estilos["Heading2"]
        ),
        Spacer(1, 0.3 * cm),
        tabla([
            ["Cliente", despacho.cliente.razon_social, "RUC", despacho.cliente.ruc],
            ["Origen", despacho.origen, "Destino", despacho.destino],
            ["Fecha de despacho",
             despacho.fecha_despacho.strftime("%d/%m/%Y %H:%M"),
             "Estado", despacho.estado],
            ["Conductor", despacho.conductor.nombre_completo,
             "Licencia", f"{despacho.conductor.licencia} ({despacho.conductor.categoria_licencia})"],
            ["Placa tracto", despacho.ciguena.placa_tracto,
             "Placa remolque", despacho.ciguena.placa_remolque],
            ["Distancia (km)", f"{despacho.distancia_km:,.2f}",
             "Vehículos", str(despacho.cantidad_vehiculos)],
        ], [3.4 * cm, 5.1 * cm, 3.0 * cm, 5.5 * cm]),
        Spacer(1, 0.5 * cm),
        Paragraph("Vehículos transportados", estilos["Heading3"]),
    ]

    filas = [["N°", "VIN", "Marca", "Modelo", "Año", "Color"]]

    for n, v in enumerate(despacho.vehiculos, start=1):
        filas.append([str(n), v.vin, v.marca, v.modelo, str(v.anio), v.color])

    elementos.append(
        tabla(filas, [1.0 * cm, 5.2 * cm, 3.0 * cm, 3.6 * cm, 1.6 * cm, 2.6 * cm], True)
    )

    elementos += [
        Spacer(1, 0.5 * cm),
        Paragraph(
            f"Tarifa por vehículo: S/ {despacho.tarifa_por_vehiculo:,.2f} &nbsp;|&nbsp; "
            f"<b>Flete total: S/ {despacho.flete_total:,.2f}</b>",
            estilos["Normal"]
        ),
        Spacer(1, 2.2 * cm),
        tabla([
            ["______________________", "______________________"],
            ["Firma del conductor", "Recepción conforme (cliente)"],
        ], [8.5 * cm, 8.5 * cm]),
        Spacer(1, 0.4 * cm),
        Paragraph(
            f"Generado el {datetime.now():%d/%m/%Y %H:%M} por {g.usuario.nombre}",
            estilos["Italic"]
        ),
    ]

    doc.build(elementos)
    buffer.seek(0)

    registrar_bitacora("despachos", "grt_pdf", despacho.numero_grt)

    return send_file(
        buffer,
        mimetype="application/pdf",
        download_name=f"GRT_{despacho.numero_grt}.pdf"
    )


# ============================================================
# 12. PÁGINAS DE ERROR
# ============================================================

MENSAJES_ERROR = {
    400: "Solicitud no válida o sesión de formulario vencida. Vuelve a intentarlo.",
    403: "No tienes permisos para acceder a este módulo.",
    404: "El recurso solicitado no existe.",
    413: "El archivo supera el tamaño máximo permitido (8 MB).",
    500: "Ocurrió un error interno. El incidente fue registrado.",
}


def _pagina_error(codigo):

    return render_template(
        "error.html",
        codigo=codigo,
        mensaje=MENSAJES_ERROR.get(codigo, "Error")
    ), codigo


for _codigo in (400, 403, 404, 413):
    app.register_error_handler(_codigo, lambda e, c=_codigo: _pagina_error(c))


@app.errorhandler(500)
def error_interno(error):

    db.session.rollback()
    app.logger.exception("Error 500")

    return _pagina_error(500)


@app.template_global()
def foto_visible(foto_url):
    return url_visible(foto_url)


# ============================================================
# 13. INICIO DEL SERVIDOR
# ============================================================

if __name__ == "__main__":

    app.run(
        host="0.0.0.0",
        port=int(os.environ.get("PORT", 5000)),
        debug=os.environ.get("FLASK_DEBUG", "0") == "1"
    )
