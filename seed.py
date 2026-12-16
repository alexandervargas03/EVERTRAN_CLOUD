
import os
from datetime import date, datetime, timedelta
from decimal import Decimal


from models import (
    db,
    Cliente,
    Ciguenia,
    Conductor,
    VehiculoVIN,
    InspeccionPDI,
    Despacho,
    EventoDespacho,
    GastoOperativo,
    Usuario
)

# Reutiliza la app (y por tanto DATABASE_URL / SQLite) de app.py
from app import app


# ============================================================
# USUARIOS DEMO (uno por rol)
# ============================================================

def crear_usuarios():
    """Idempotente: crea los usuarios que falten. Clave por variable DEMO_PASSWORD."""

    clave = os.environ.get("DEMO_PASSWORD", "Evertran2026!")

    demo = [
        ("admin", "Administrador del sistema", "admin"),
        ("gerente", "Gerente de operaciones", "gerente"),
        ("operador", "Operador logístico", "operador"),
        ("inspector", "Inspector PDI", "inspector"),
    ]

    for username, nombre, rol in demo:
        if not Usuario.query.filter_by(username=username).first():
            u = Usuario(username=username, nombre=nombre, rol=rol)
            u.set_password(clave)
            db.session.add(u)

    db.session.commit()


# ============================================================
# PLAZOS (ETA) Y LÍNEA DE TIEMPO DE LOS DESPACHOS DEMO
# ============================================================
# Datos de DEMOSTRACIÓN para mostrar el seguimiento y los retrasos.
# Se aplican solo a los 4 despachos de ejemplo y solo si les falta la ETA
# (así también actualizan una base ya desplegada sin borrar nada).

PLAZOS_DEMO = {
    "GRT-2026-001": {
        "eta": datetime(2026, 11, 12, 12, 0),
        "entrega": datetime(2026, 11, 12, 17, 0),
    },
    "GRT-2026-002": {
        "eta": datetime(2026, 11, 16, 18, 0),
        "entrega": datetime(2026, 11, 16, 15, 0),
    },
    # ETA ya vencida: aparece como atrasado en el dashboard y en seguimiento.
    "GRT-2026-003": {"eta": datetime(2026, 12, 5, 18, 0)},
    # ETA relativa a la primera carga: aparece "en plazo".
    "GRT-2026-004": {"eta_en_horas": 24},
}

EVENTOS_DEMO = {
    "GRT-2026-003": [
        (datetime(2026, 12, 3, 15, 0), "Punto de control", "Nasca",
         "Paso por punto de control."),
        (datetime(2026, 12, 4, 20, 0), "Incidencia", "Abancay",
         "Demora por tránsito detenido en la carretera."),
    ],
    "GRT-2026-004": [
        (datetime(2026, 12, 4, 12, 0), "Punto de control", "La Oroya",
         "Paso por punto de control."),
    ],
}


def completar_plazos_demo():
    """Idempotente: completa ETA, entrega coherente y eventos de los despachos demo."""

    cambios = False

    for grt, datos in PLAZOS_DEMO.items():

        despacho = Despacho.query.filter_by(numero_grt=grt).first()

        if not despacho:
            continue

        # Corrige entregas anteriores a la salida (dato demo inconsistente).
        entrega = datos.get("entrega")

        if (
            entrega
            and despacho.fecha_entrega
            and despacho.fecha_entrega < despacho.fecha_despacho
        ):
            despacho.fecha_entrega = entrega
            cambios = True

        if despacho.fecha_estimada_entrega is None:
            if "eta" in datos:
                despacho.fecha_estimada_entrega = datos["eta"]
            else:
                despacho.fecha_estimada_entrega = (
                    datetime.now() + timedelta(hours=datos["eta_en_horas"])
                )
            cambios = True

        if not despacho.eventos:

            despacho.eventos.append(EventoDespacho(
                tipo="Despacho confirmado",
                descripcion="Salida del patio hacia " + despacho.destino + ".",
                ubicacion=despacho.origen,
                usuario="sistema",
                fecha=despacho.fecha_despacho
            ))

            for fecha, tipo, ubicacion, descripcion in EVENTOS_DEMO.get(grt, []):
                despacho.eventos.append(EventoDespacho(
                    tipo=tipo,
                    descripcion=descripcion,
                    ubicacion=ubicacion,
                    usuario="sistema",
                    fecha=fecha
                ))

            if despacho.estado == "Entregado" and despacho.fecha_entrega:
                despacho.eventos.append(EventoDespacho(
                    tipo="Entrega confirmada",
                    descripcion="Entrega registrada.",
                    ubicacion=despacho.destino,
                    usuario="sistema",
                    fecha=despacho.fecha_entrega
                ))

            cambios = True

    if cambios:
        db.session.commit()


# ============================================================
# GENERACIÓN DE DATOS
# ============================================================

def cargar_datos():

    with app.app_context():

        db.create_all()

        crear_usuarios()

        # Evita duplicar registros si se ejecuta nuevamente.
        if Cliente.query.first():
            completar_plazos_demo()
            print("La base de datos ya contiene datos.")
            print("No se realizaron cambios.")
            return

        print("Iniciando carga de datos de EVERTRAN CLOUD...")

        # ----------------------------------------------------
        # 1. CLIENTES AUTOMOTRICES
        # ----------------------------------------------------

        clientes_data = [
            {
                "razon_social": "Toyota del Perú S.A.",
                "ruc": "20100132592",
                "marca": "Toyota",
                "contacto": "Carlos Mendoza",
                "telefono": "987654321",
                "correo": "logistica@toyotaperu.com.pe",
                "direccion": "Av. República de Panamá, Lima"
            },
            {
                "razon_social": "Hyundai Perú S.A.C.",
                "ruc": "20512345671",
                "marca": "Hyundai",
                "contacto": "María Torres",
                "telefono": "986543210",
                "correo": "operaciones@hyundai.pe",
                "direccion": "Av. Javier Prado, Lima"
            },
            {
                "razon_social": "Kia Import Perú S.A.C.",
                "ruc": "20601234567",
                "marca": "Kia",
                "contacto": "Jorge Ramírez",
                "telefono": "985432109",
                "correo": "logistica@kiaperu.pe",
                "direccion": "San Isidro, Lima"
            },
            {
                "razon_social": "Chery Perú S.A.C.",
                "ruc": "20609876543",
                "marca": "Chery",
                "contacto": "Lucía Fernández",
                "telefono": "984321098",
                "correo": "operaciones@chery.pe",
                "direccion": "Surco, Lima"
            }
        ]

        clientes = []

        for data in clientes_data:
            cliente = Cliente(**data)
            db.session.add(cliente)
            clientes.append(cliente)

        db.session.flush()

        # ----------------------------------------------------
        # 2. FLOTA CIGÜEÑA
        # ----------------------------------------------------

        ciguenas_data = [
            {
                "placa_tracto": "BVK-721",
                "placa_remolque": "T8A-921",
                "marca": "Volvo",
                "modelo": "FH 460",
                "capacidad_maxima": 10,
                "estado_operativo": "Disponible",
                "vencimiento_revision_tecnica": date(2027, 8, 15)
            },
            {
                "placa_tracto": "BVK-722",
                "placa_remolque": "T8A-922",
                "marca": "Scania",
                "modelo": "R450",
                "capacidad_maxima": 8,
                "estado_operativo": "Disponible",
                "vencimiento_revision_tecnica": date(2027, 9, 20)
            },
            {
                "placa_tracto": "BVK-723",
                "placa_remolque": "T8A-923",
                "marca": "Mercedes-Benz",
                "modelo": "Actros 2545",
                "capacidad_maxima": 10,
                "estado_operativo": "En Ruta",
                "vencimiento_revision_tecnica": date(2027, 10, 10)
            },
            {
                "placa_tracto": "BVK-724",
                "placa_remolque": "T8A-924",
                "marca": "Volvo",
                "modelo": "FM 420",
                "capacidad_maxima": 6,
                "estado_operativo": "En Ruta",
                "vencimiento_revision_tecnica": date(2027, 7, 12)
            },
            {
                "placa_tracto": "BVK-725",
                "placa_remolque": "T8A-925",
                "marca": "Scania",
                "modelo": "G410",
                "capacidad_maxima": 8,
                "estado_operativo": "Mantenimiento",
                "vencimiento_revision_tecnica": date(2027, 11, 5)
            }
        ]

        ciguenas = []

        for data in ciguenas_data:
            ciguena = Ciguenia(**data)
            db.session.add(ciguena)
            ciguenas.append(ciguena)

        db.session.flush()

        # ----------------------------------------------------
        # 3. CONDUCTORES
        # ----------------------------------------------------

        conductores_data = [
            {
                "nombres": "Luis Alberto",
                "apellidos": "Quispe Rojas",
                "dni": "45678912",
                "licencia": "Q45678912",
                "categoria_licencia": "A-IIIc",
                "telefono": "987111222",
                "correo": "luis.quispe@evertran.pe",
                "estado": "Disponible"
            },
            {
                "nombres": "Jorge Manuel",
                "apellidos": "Ramírez Soto",
                "dni": "46789123",
                "licencia": "R46789123",
                "categoria_licencia": "A-IIIc",
                "telefono": "986222333",
                "correo": "jorge.ramirez@evertran.pe",
                "estado": "Disponible"
            },
            {
                "nombres": "Pedro Antonio",
                "apellidos": "García Flores",
                "dni": "47891234",
                "licencia": "G47891234",
                "categoria_licencia": "A-IIIc",
                "telefono": "985333444",
                "correo": "pedro.garcia@evertran.pe",
                "estado": "En Ruta"
            },
            {
                "nombres": "Miguel Ángel",
                "apellidos": "Torres Díaz",
                "dni": "48912345",
                "licencia": "T48912345",
                "categoria_licencia": "A-IIIc",
                "telefono": "984444555",
                "correo": "miguel.torres@evertran.pe",
                "estado": "En Ruta"
            },
            {
                "nombres": "Ricardo José",
                "apellidos": "Vargas León",
                "dni": "49123456",
                "licencia": "V49123456",
                "categoria_licencia": "A-IIIc",
                "telefono": "983555666",
                "correo": "ricardo.vargas@evertran.pe",
                "estado": "Disponible"
            }
        ]

        conductores = []

        for data in conductores_data:
            conductor = Conductor(**data)
            db.session.add(conductor)
            conductores.append(conductor)

        db.session.flush()

        # ----------------------------------------------------
        # 4. INVENTARIO DE 24 VEHÍCULOS
        # ----------------------------------------------------

        modelos = {
            "Toyota": [
                ("Corolla Cross", "Blanco"),
                ("Hilux", "Plata"),
                ("Yaris", "Rojo"),
                ("Fortuner", "Negro"),
                ("Raize", "Gris")
            ],
            "Hyundai": [
                ("Tucson", "Blanco"),
                ("Creta", "Azul"),
                ("Accent", "Plata"),
                ("Santa Fe", "Negro"),
                ("Grand i10", "Rojo")
            ],
            "Kia": [
                ("Sportage", "Gris"),
                ("Seltos", "Blanco"),
                ("Sonet", "Azul"),
                ("Rio", "Plata"),
                ("Sorento", "Negro")
            ],
            "Chery": [
                ("Tiggo 7 Pro", "Blanco"),
                ("Tiggo 4 Pro", "Rojo"),
                ("Tiggo 8 Pro", "Negro"),
                ("Arrizo 5", "Gris"),
                ("Tiggo 2", "Azul")
            ]
        }

        # VIN simulados de 17 caracteres.
        # Se excluyen las letras I, O y Q.

        vins = [
            "JTDBR32E10J123451",
            "JTDBR32E10J123452",
            "JTDBR32E10J123453",
            "JTDBR32E10J123454",
            "KMHJT81BPNU123451",
            "KMHJT81BPNU123452",
            "KMHJT81BPNU123453",
            "KMHJT81BPNU123454",
            "KNAPM81ABN7123451",
            "KNAPM81ABN7123452",
            "KNAPM81ABN7123453",
            "KNAPM81ABN7123454",
            "LVVDB21B7ND123451",
            "LVVDB21B7ND123452",
            "LVVDB21B7ND123453",
            "LVVDB21B7ND123454",
            "JTDBR32E10J123455",
            "KMHJT81BPNU123455",
            "KNAPM81ABN7123455",
            "LVVDB21B7ND123455",
            "JTDBR32E10J123456",
            "KMHJT81BPNU123456",
            "KNAPM81ABN7123456",
            "LVVDB21B7ND123456"
        ]

        vehiculos = []

        for i in range(24):

            marca = list(modelos.keys())[i % 4]

            modelo, color = modelos[marca][(i // 4) % 5]

            cliente = next(
                c for c in clientes if c.marca == marca
            )

            if i < 4:
                estado = "En Puerto Callao"
                ubicacion = "Terminal Portuario del Callao"

            elif i < 10:
                estado = "En Patio Lurín"
                ubicacion = f"Zona A - Fila {i:02d} - Celda 08"

            elif i < 13:
                estado = "En Taller PDI"
                ubicacion = "Taller PDI - Zona de inspección"

            elif i < 16:
                estado = "Listo para Despacho"
                ubicacion = f"Zona B - Fila {i:02d} - Celda 03"

            elif i < 20:
                estado = "En Tránsito"
                ubicacion = None

            else:
                estado = "Entregado"
                ubicacion = None

            vehiculo = VehiculoVIN(
                vin=vins[i],
                marca=marca,
                modelo=modelo,
                color=color,
                anio=2026,
                cliente_id=cliente.id,
                ubicacion_patio=ubicacion,
                estado=estado,
                fecha_ingreso=date(2026, 11, 1 + (i % 25)),
                observaciones="Unidad nueva para distribución nacional."
            )

            db.session.add(vehiculo)
            vehiculos.append(vehiculo)

        db.session.flush()

        # ----------------------------------------------------
        # 5. INSPECCIONES PDI
        # ----------------------------------------------------

        for i in range(6, 24):

            if 10 <= i <= 12:
                dictamen = "Observado"

                inspeccion = InspeccionPDI(
                    vehiculo_id=vehiculos[i].id,
                    inspector="Carlos Mendoza",
                    fecha_inspeccion=datetime(2026, 11, 20),
                    carroceria_ok=False,
                    lunas_ok=True,
                    neumaticos_ok=True,
                    accesorios_ok=True,
                    nivel_combustible=Decimal("45.00"),
                    observaciones="Se detectaron detalles que requieren revisión.",
                    danos_detectados="Observación de carrocería pendiente de corrección.",
                    dictamen=dictamen
                )

            else:
                dictamen = "Aprobado PDI"

                inspeccion = InspeccionPDI(
                    vehiculo_id=vehiculos[i].id,
                    inspector="Carlos Mendoza",
                    fecha_inspeccion=datetime(2026, 11, 20),
                    carroceria_ok=True,
                    lunas_ok=True,
                    neumaticos_ok=True,
                    accesorios_ok=True,
                    nivel_combustible=Decimal("65.00"),
                    observaciones="Unidad conforme al protocolo de inspección.",
                    danos_detectados="Sin daños detectados.",
                    dictamen=dictamen
                )

            db.session.add(inspeccion)

        db.session.flush()

        # ----------------------------------------------------
        # 6. CUATRO DESPACHOS HISTÓRICOS Y ACTIVOS
        # ----------------------------------------------------

        despachos_data = [
            {
                "numero_grt": "GRT-2026-001",
                "ciguena": ciguenas[0],
                "conductor": conductores[0],
                "cliente": clientes[0],
                "origen": "Patio Evertran - Lurín",
                "destino": "Arequipa - Concesionario Toyota",
                "fecha": datetime(2026, 11, 10, 8, 30),
                "distancia": Decimal("1010.00"),
                "tarifa": Decimal("1800.00"),
                "vehiculos": [vehiculos[20], vehiculos[21]],
                "estado": "Entregado",
                "gastos": [
                    ("Combustible", "Combustible ruta Lima - Arequipa", 850),
                    ("Peajes", "Peajes de carretera", 120),
                    ("Viáticos", "Alimentación del conductor", 100)
                ]
            },
            {
                "numero_grt": "GRT-2026-002",
                "ciguena": ciguenas[1],
                "conductor": conductores[1],
                "cliente": clientes[1],
                "origen": "Patio Evertran - Lurín",
                "destino": "Trujillo - Concesionario Hyundai",
                "fecha": datetime(2026, 11, 15, 9, 0),
                "distancia": Decimal("560.00"),
                "tarifa": Decimal("1450.00"),
                "vehiculos": [vehiculos[22], vehiculos[23]],
                "estado": "Entregado",
                "gastos": [
                    ("Combustible", "Combustible ruta Lima - Trujillo", 600),
                    ("Peajes", "Peajes de carretera", 90),
                    ("Viáticos", "Alimentación y alojamiento", 120)
                ]
            },
            {
                "numero_grt": "GRT-2026-003",
                "ciguena": ciguenas[2],
                "conductor": conductores[2],
                "cliente": clientes[0],
                "origen": "Patio Evertran - Lurín",
                "destino": "Cusco - Concesionario Toyota",
                "fecha": datetime(2026, 12, 3, 7, 30),
                "distancia": Decimal("1100.00"),
                "tarifa": Decimal("2200.00"),
                "vehiculos": [vehiculos[16], vehiculos[17]],
                "estado": "En Curso",
                "gastos": [
                    ("Combustible", "Combustible de ruta", 700),
                    ("Peajes", "Peajes de carretera", 100),
                    ("Viáticos", "Viáticos del conductor", 150)
                ]
            },
            {
                "numero_grt": "GRT-2026-004",
                "ciguena": ciguenas[3],
                "conductor": conductores[3],
                "cliente": clientes[2],
                "origen": "Patio Evertran - Lurín",
                "destino": "Huancayo - Concesionario Kia",
                "fecha": datetime(2026, 12, 4, 8, 0),
                "distancia": Decimal("305.00"),
                "tarifa": Decimal("1300.00"),
                "vehiculos": [vehiculos[18], vehiculos[19]],
                "estado": "En Curso",
                "gastos": [
                    ("Combustible", "Combustible de ruta", 450),
                    ("Peajes", "Peajes de carretera", 80),
                    ("Viáticos", "Viáticos del conductor", 100)
                ]
            }
        ]

        for data in despachos_data:

            despacho = Despacho(
                numero_grt=data["numero_grt"],
                ciguena_id=data["ciguena"].id,
                conductor_id=data["conductor"].id,
                cliente_id=data["cliente"].id,
                origen=data["origen"],
                destino=data["destino"],
                fecha_despacho=data["fecha"],
                fecha_entrega=(
                    datetime(2026, 11, 12, 17, 0)
                    if data["estado"] == "Entregado"
                    else None
                ),
                distancia_km=data["distancia"],
                tarifa_por_vehiculo=data["tarifa"],
                flete_total=(
                    data["tarifa"] * len(data["vehiculos"])
                ),
                estado=data["estado"],
                observaciones="Despacho de vehículos nuevos."
            )

            despacho.vehiculos = data["vehiculos"]

            db.session.add(despacho)
            db.session.flush()

            for categoria, descripcion, monto in data["gastos"]:

                gasto = GastoOperativo(
                    despacho_id=despacho.id,
                    categoria=categoria,
                    descripcion=descripcion,
                    monto=Decimal(str(monto)),
                    fecha_gasto=data["fecha"].date(),
                    comprobante=f"COMP-{despacho.id}-{categoria[:3].upper()}"
                )

                db.session.add(gasto)

        db.session.commit()

        completar_plazos_demo()

        print("\n==========================================")
        print(" EVERTRAN CLOUD - CARGA COMPLETADA")
        print("==========================================")
        print("Base de datos:", app.config["SQLALCHEMY_DATABASE_URI"].split("@")[-1])
        print(f"Clientes: {Cliente.query.count()}")
        print(f"Cigüeñas: {Ciguenia.query.count()}")
        print(f"Conductores: {Conductor.query.count()}")
        print(f"Vehículos VIN: {VehiculoVIN.query.count()}")
        print(f"Inspecciones PDI: {InspeccionPDI.query.count()}")
        print(f"Despachos: {Despacho.query.count()}")
        print(f"Gastos: {GastoOperativo.query.count()}")

        print("\nCarga de datos finalizada correctamente.")


if __name__ == "__main__":
    cargar_datos()
