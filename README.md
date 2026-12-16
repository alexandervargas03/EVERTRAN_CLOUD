# EVERTRAN CLOUD v2.0

Sistema TMS/WMS para logística automotriz (Puerto del Callao → Patio Lurín → concesionarios):
inventario por VIN, inspección PDI con evidencia fotográfica, despachos con Guía de Remisión (PDF),
flota de cigüeñas, conductores, gastos operativos, reportes gerenciales y bitácora de auditoría.

## Novedades v3: seguimiento y control de retrasos
- **ETA obligatoria** en cada despacho (fecha y hora estimada de entrega) para medir el cumplimiento.
- **Línea de tiempo** por despacho: salida, puntos de control, incidencias, llegada y entrega (quién y cuándo).
- **Pantalla Seguimiento** (`/seguimiento`): despachos en curso con su estado de plazo (en plazo / atrasado), último evento, incidencias recientes y revisiones técnicas por vencer.
- **Dashboard**: despachos en curso, atrasados, % de entregas a tiempo y tiempo de ciclo promedio. Todo se calcula con los despachos registrados.
- **Actualización sin perder datos**: al arrancar, la app agrega la columna `fecha_estimada_entrega` si falta y crea la tabla de eventos.
- Los datos de ETA y eventos de los 4 despachos de ejemplo son de **demostración**.
- El contenedor usa la hora de Lima (`TZ=America/Lima`) para que las ETA se comparen en hora local.

## Mapa de seguimiento
- **Detalle del despacho** y **/seguimiento** muestran un mapa real (OpenStreetMap + Leaflet) con origen (A), destino (B), la ruta por carretera y el camión 🚛.
- **GPS real:** el conductor u operador abre el despacho desde su celular y pulsa *Compartir mi ubicación* (reporta cada 20 s; requiere HTTPS y permiso de ubicación). El mapa se refresca solo.
- **Sin GPS:** la posición se estima según el tiempo transcurrido frente a la ETA y se indica como "estimada".
- El destino se reconoce por el nombre de la ciudad (lista `CIUDADES_PE` en `app.py`); también se pueden guardar coordenadas exactas en `destino_lat/destino_lng`.
- La ruta por carretera usa el servicio público de OSRM; para producción se recomienda uno propio o de pago. Si no responde, se dibuja una línea recta.
- API: `GET /api/despacho/<id>/mapa`, `GET /api/mapa/en-curso`, `POST /api/despacho/<id>/posicion`.

## Arquitectura (resumen)
Navegador → Application Load Balancer → contenedor Docker (Flask + gunicorn) en AWS Elastic Beanstalk
→ **Amazon RDS PostgreSQL** (datos) y **Amazon S3** (fotos). Logs en **CloudWatch**.
La app es *stateless* y se configura solo por variables de entorno (12-factor).

## Ejecutar en local (sin Docker)
```bash
python -m venv venv && venv\Scripts\activate        # Windows  (Linux/Mac: source venv/bin/activate)
pip install -r requirements-dev.txt
python seed.py            # crea tablas, usuarios demo y datos de ejemplo (SQLite)
python app.py             # http://localhost:5000
```

## Ejecutar con Docker + PostgreSQL (equivalente a la nube)
```bash
docker compose up --build        # http://localhost:8000
```

## Usuarios demo (clave: variable DEMO_PASSWORD, por defecto `Evertran2026!`)
| Usuario   | Rol       | Acceso |
|-----------|-----------|--------|
| admin     | admin     | Todo, incluida la bitácora |
| gerente   | gerente   | Dashboard, despachos y reportes (solo lectura) |
| operador  | operador  | Inventario, despachos, flota, recursos y finanzas |
| inspector | inspector | Dashboard, inventario (lectura) e inspección PDI |

## Variables de entorno
Ver `.env.example`. Las críticas: `SECRET_KEY` (obligatoria en producción), `DATABASE_URL`, `S3_BUCKET`.

## Pruebas
```bash
pytest -q tests                                   # SQLite temporal
TEST_DATABASE_URL=postgresql://... pytest -q tests  # contra PostgreSQL
```

## Despliegue en AWS
Ver `DESPLIEGUE_AWS.md` y `LISTA_ANTES_DE_DESPLEGAR.md`.

## Salud
`GET /health` → `{"status":"ok","db":"ok"}` (lo usa el balanceador de carga).
