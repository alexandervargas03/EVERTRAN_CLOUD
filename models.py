
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import CheckConstraint, UniqueConstraint
from datetime import datetime
from werkzeug.security import generate_password_hash, check_password_hash

db = SQLAlchemy()


# ============================================================
# 1. CLIENTES AUTOMOTRICES
# ============================================================

class Cliente(db.Model):
    __tablename__ = "clientes"

    id = db.Column(db.Integer, primary_key=True)
    razon_social = db.Column(db.String(150), nullable=False)
    ruc = db.Column(db.String(11), unique=True, nullable=False)
    marca = db.Column(db.String(80), nullable=False)
    contacto = db.Column(db.String(120))
    telefono = db.Column(db.String(20))
    correo = db.Column(db.String(120))
    direccion = db.Column(db.String(200))
    estado = db.Column(db.String(20), default="Activo", nullable=False)
    fecha_registro = db.Column(db.DateTime, default=datetime.now)

    vehiculos = db.relationship("VehiculoVIN", back_populates="cliente")
    despachos = db.relationship("Despacho", back_populates="cliente")

    def __repr__(self):
        return f"<Cliente {self.razon_social}>"


# ============================================================
# 2. FLOTA CIGÜEÑA
# ============================================================

class Ciguenia(db.Model):
    __tablename__ = "ciguenas"

    id = db.Column(db.Integer, primary_key=True)
    placa_tracto = db.Column(db.String(10), unique=True, nullable=False)
    placa_remolque = db.Column(db.String(10), unique=True, nullable=False)
    marca = db.Column(db.String(80), nullable=False)
    modelo = db.Column(db.String(80), nullable=False)

    capacidad_maxima = db.Column(db.Integer, nullable=False)

    estado_operativo = db.Column(
        db.String(30),
        default="Disponible",
        nullable=False
    )

    vencimiento_revision_tecnica = db.Column(db.Date, nullable=False)
    observaciones = db.Column(db.Text)
    fecha_registro = db.Column(db.DateTime, default=datetime.now)

    __table_args__ = (
        CheckConstraint(
            "capacidad_maxima > 0",
            name="ck_ciguena_capacidad_positiva"
        ),
    )

    despachos = db.relationship("Despacho", back_populates="ciguena")

    def __repr__(self):
        return f"<Ciguenia {self.placa_tracto}>"


# ============================================================
# 3. CONDUCTORES
# ============================================================

class Conductor(db.Model):
    __tablename__ = "conductores"

    id = db.Column(db.Integer, primary_key=True)
    nombres = db.Column(db.String(100), nullable=False)
    apellidos = db.Column(db.String(100), nullable=False)
    dni = db.Column(db.String(8), unique=True, nullable=False)
    licencia = db.Column(db.String(20), unique=True, nullable=False)
    categoria_licencia = db.Column(
        db.String(10),
        default="A-IIIc",
        nullable=False
    )
    telefono = db.Column(db.String(20))
    correo = db.Column(db.String(120))
    estado = db.Column(db.String(20), default="Disponible", nullable=False)
    fecha_registro = db.Column(db.DateTime, default=datetime.now)

    despachos = db.relationship("Despacho", back_populates="conductor")

    @property
    def nombre_completo(self):
        return f"{self.nombres} {self.apellidos}"

    def __repr__(self):
        return f"<Conductor {self.nombre_completo}>"


# ============================================================
# 4. INVENTARIO VEHICULAR POR VIN
# ============================================================

class VehiculoVIN(db.Model):
    __tablename__ = "vehiculos_vin"

    id = db.Column(db.Integer, primary_key=True)

    vin = db.Column(db.String(17), unique=True, nullable=False)
    marca = db.Column(db.String(60), nullable=False)
    modelo = db.Column(db.String(80), nullable=False)
    color = db.Column(db.String(40), nullable=False)
    anio = db.Column(db.Integer, nullable=False)

    cliente_id = db.Column(
        db.Integer,
        db.ForeignKey("clientes.id"),
        nullable=False
    )

    ubicacion_patio = db.Column(db.String(120))

    estado = db.Column(
        db.String(40),
        default="En Puerto Callao",
        nullable=False
    )

    fecha_ingreso = db.Column(db.Date, nullable=False)
    observaciones = db.Column(db.Text)

    cliente = db.relationship("Cliente", back_populates="vehiculos")

    inspecciones = db.relationship(
        "InspeccionPDI",
        back_populates="vehiculo",
        cascade="all, delete-orphan"
    )

    despachos = db.relationship(
        "Despacho",
        secondary="despacho_vehiculos",
        back_populates="vehiculos"
    )

    __table_args__ = (
        CheckConstraint(
            "length(vin) = 17",
            name="ck_vehiculo_vin_17"
        ),
    )

    def __repr__(self):
        return f"<VehiculoVIN {self.vin}>"


# ============================================================
# 5. INSPECCIONES PDI Y CONTROL DE DAÑOS
# ============================================================

class InspeccionPDI(db.Model):
    __tablename__ = "inspecciones_pdi"

    id = db.Column(db.Integer, primary_key=True)

    vehiculo_id = db.Column(
        db.Integer,
        db.ForeignKey("vehiculos_vin.id"),
        nullable=False
    )

    inspector = db.Column(db.String(120), nullable=False)
    fecha_inspeccion = db.Column(db.DateTime, default=datetime.now)

    carroceria_ok = db.Column(db.Boolean, default=True, nullable=False)
    lunas_ok = db.Column(db.Boolean, default=True, nullable=False)
    neumaticos_ok = db.Column(db.Boolean, default=True, nullable=False)
    accesorios_ok = db.Column(db.Boolean, default=True, nullable=False)

    nivel_combustible = db.Column(db.Numeric(5, 2), default=50)

    observaciones = db.Column(db.Text)
    danos_detectados = db.Column(db.Text)

    dictamen = db.Column(
        db.String(30),
        default="Observado",
        nullable=False
    )

    # Evidencia fotográfica (URL de S3 o ruta local de respaldo)
    foto_url = db.Column(db.String(300))

    vehiculo = db.relationship("VehiculoVIN", back_populates="inspecciones")

    def __repr__(self):
        return f"<InspeccionPDI {self.vehiculo_id} - {self.dictamen}>"


# ============================================================
# 6. RELACIÓN ENTRE DESPACHOS Y VEHÍCULOS
# ============================================================

despacho_vehiculos = db.Table(
    "despacho_vehiculos",

    db.Column(
        "despacho_id",
        db.Integer,
        db.ForeignKey("despachos.id"),
        primary_key=True
    ),

    db.Column(
        "vehiculo_id",
        db.Integer,
        db.ForeignKey("vehiculos_vin.id"),
        primary_key=True
    )
)


# ============================================================
# 7. DESPACHOS Y HOJAS DE RUTA
# ============================================================

class Despacho(db.Model):
    __tablename__ = "despachos"

    id = db.Column(db.Integer, primary_key=True)

    numero_grt = db.Column(db.String(40), unique=True, nullable=False)

    ciguena_id = db.Column(
        db.Integer,
        db.ForeignKey("ciguenas.id"),
        nullable=False
    )

    conductor_id = db.Column(
        db.Integer,
        db.ForeignKey("conductores.id"),
        nullable=False
    )

    cliente_id = db.Column(
        db.Integer,
        db.ForeignKey("clientes.id"),
        nullable=False
    )

    origen = db.Column(db.String(120), nullable=False)
    destino = db.Column(db.String(120), nullable=False)

    fecha_despacho = db.Column(db.DateTime, default=datetime.now)
    fecha_entrega = db.Column(db.DateTime)

    # ETA: fecha y hora comprometidas de entrega. Permite medir retrasos.
    fecha_estimada_entrega = db.Column(db.DateTime)

    distancia_km = db.Column(db.Numeric(10, 2), default=0)

    tarifa_por_vehiculo = db.Column(
        db.Numeric(12, 2),
        nullable=False
    )

    flete_total = db.Column(
        db.Numeric(12, 2),
        nullable=False
    )

    estado = db.Column(
        db.String(30),
        default="En Curso",
        nullable=False
    )

    observaciones = db.Column(db.Text)

    # Coordenadas opcionales (si faltan, se deducen del nombre de la ciudad)
    origen_lat = db.Column(db.Float)
    origen_lng = db.Column(db.Float)
    destino_lat = db.Column(db.Float)
    destino_lng = db.Column(db.Float)

    ciguena = db.relationship("Ciguenia", back_populates="despachos")
    conductor = db.relationship("Conductor", back_populates="despachos")
    cliente = db.relationship("Cliente", back_populates="despachos")

    vehiculos = db.relationship(
        "VehiculoVIN",
        secondary=despacho_vehiculos,
        back_populates="despachos"
    )

    gastos = db.relationship(
        "GastoOperativo",
        back_populates="despacho",
        cascade="all, delete-orphan"
    )

    eventos = db.relationship(
        "EventoDespacho",
        back_populates="despacho",
        cascade="all, delete-orphan",
        order_by="EventoDespacho.id"
    )

    @property
    def estado_plazo(self):
        """En plazo / Atrasado (en curso) o A tiempo / Con retraso (entregado)."""

        eta = self.fecha_estimada_entrega

        if not eta:
            return "Sin ETA"

        if self.estado == "En Curso":
            return "Atrasado" if datetime.now() > eta else "En plazo"

        if self.fecha_entrega:
            return "A tiempo" if self.fecha_entrega <= eta else "Con retraso"

        return "Sin ETA"

    @property
    def esta_atrasado(self):
        return self.estado_plazo == "Atrasado"

    @property
    def retraso(self):
        """timedelta de retraso (en curso: hasta ahora; entregado: real). None si no hay."""

        eta = self.fecha_estimada_entrega

        if not eta:
            return None

        if self.estado == "En Curso":
            referencia = datetime.now()
        else:
            referencia = self.fecha_entrega

        if referencia and referencia > eta:
            return referencia - eta

        return None

    @property
    def ultimo_evento(self):
        return self.eventos[-1] if self.eventos else None

    @property
    def cantidad_vehiculos(self):
        return len(self.vehiculos)

    @property
    def total_gastos(self):
        return sum(
            (gasto.monto for gasto in self.gastos),
            start=0
        )

    @property
    def rentabilidad(self):
        return self.flete_total - self.total_gastos

    def __repr__(self):
        return f"<Despacho {self.numero_grt}>"


# ============================================================
# 7B. EVENTOS DEL DESPACHO (seguimiento / línea de tiempo)
# ============================================================

class EventoDespacho(db.Model):
    __tablename__ = "eventos_despacho"

    id = db.Column(db.Integer, primary_key=True)

    despacho_id = db.Column(
        db.Integer,
        db.ForeignKey("despachos.id"),
        nullable=False,
        index=True
    )

    # Despacho confirmado, Punto de control, Incidencia,
    # Llegada al destino, Entrega confirmada
    tipo = db.Column(db.String(40), nullable=False)

    descripcion = db.Column(db.String(300))
    ubicacion = db.Column(db.String(120))
    usuario = db.Column(db.String(80))

    fecha = db.Column(db.DateTime, default=datetime.now, nullable=False)

    despacho = db.relationship("Despacho", back_populates="eventos")

    def __repr__(self):
        return f"<EventoDespacho {self.tipo} despacho={self.despacho_id}>"


class PosicionGPS(db.Model):
    """Posición reportada de la cigüeña durante un despacho (GPS del celular)."""
    __tablename__ = "posiciones_gps"

    id = db.Column(db.Integer, primary_key=True)
    despacho_id = db.Column(
        db.Integer, db.ForeignKey("despachos.id"), nullable=False, index=True
    )
    lat = db.Column(db.Float, nullable=False)
    lng = db.Column(db.Float, nullable=False)
    velocidad_kmh = db.Column(db.Float)
    fuente = db.Column(db.String(20), default="gps")
    fecha = db.Column(db.DateTime, default=datetime.now, nullable=False)

    despacho = db.relationship("Despacho", backref=db.backref(
        "posiciones", cascade="all, delete-orphan", order_by="PosicionGPS.id"))


# ============================================================
# 8. GASTOS OPERATIVOS
# ============================================================

class GastoOperativo(db.Model):
    __tablename__ = "gastos_operativos"

    id = db.Column(db.Integer, primary_key=True)

    despacho_id = db.Column(
        db.Integer,
        db.ForeignKey("despachos.id"),
        nullable=False
    )

    categoria = db.Column(db.String(40), nullable=False)

    descripcion = db.Column(db.String(200))

    monto = db.Column(
        db.Numeric(12, 2),
        nullable=False
    )

    fecha_gasto = db.Column(db.Date, nullable=False)

    comprobante = db.Column(db.String(80))

    despacho = db.relationship("Despacho", back_populates="gastos")

    __table_args__ = (
        CheckConstraint(
            "monto >= 0",
            name="ck_gasto_monto_no_negativo"
        ),
    )

    def __repr__(self):
        return f"<GastoOperativo {self.categoria} - {self.monto}>"



# ============================================================
# 9. USUARIOS Y ROLES (SEGURIDAD)
# ============================================================

class Usuario(db.Model):
    __tablename__ = "usuarios"

    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(40), unique=True, nullable=False)
    nombre = db.Column(db.String(120), nullable=False)
    password_hash = db.Column(db.String(256), nullable=False)
    rol = db.Column(db.String(20), nullable=False, default="operador")
    activo = db.Column(db.Boolean, default=True, nullable=False)
    fecha_registro = db.Column(db.DateTime, default=datetime.now)

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

    def __repr__(self):
        return f"<Usuario {self.username} ({self.rol})>"


# ============================================================
# 10. BITÁCORA DE AUDITORÍA
# ============================================================

class Bitacora(db.Model):
    __tablename__ = "bitacora"

    id = db.Column(db.Integer, primary_key=True)
    fecha = db.Column(db.DateTime, default=datetime.now, index=True)
    usuario = db.Column(db.String(40), nullable=False)
    rol = db.Column(db.String(20))
    modulo = db.Column(db.String(40), nullable=False)
    accion = db.Column(db.String(60), nullable=False)
    detalle = db.Column(db.String(300))
    ip = db.Column(db.String(45))

    def __repr__(self):
        return f"<Bitacora {self.usuario} {self.modulo}/{self.accion}>"
