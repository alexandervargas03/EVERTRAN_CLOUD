# Despliegue de EVERTRAN CLOUD en AWS (Elastic Beanstalk + RDS + S3)

Región sugerida: **us-east-1**. Tiempo estimado: 40-60 min la primera vez.
Si usas AWS Academy / Learner Lab no puedes crear roles IAM: usa `LabRole` / `LabInstanceProfile`.

## 0. Antes de empezar
- Cuenta AWS con acceso a consola. Elige y anota: `NOMBRE` (único, minúsculas) y una clave para la BD.
- Genera la SECRET_KEY:  `python -c "import secrets;print(secrets.token_hex(32))"`

## 1. Bucket S3 (fotos de PDI)
Consola → S3 → Crear bucket → nombre `evertran-evidencias-NOMBRE` → región us-east-1 →
**Bloquear todo el acceso público: ACTIVADO** → Crear.

## 2. Grupos de seguridad (EC2 → Security Groups, VPC por defecto)
1. `sg-evertran-app`: entrada HTTP 80 desde 0.0.0.0/0.
2. `sg-evertran-db`: entrada PostgreSQL **5432 solo desde `sg-evertran-app`**.

## 3. Base de datos RDS PostgreSQL
RDS → Crear base de datos → Estándar → **PostgreSQL 16** → plantilla **Capa gratuita** →
identificador `evertran-db` → usuario `evertran` + tu clave → clase `db.t3.micro` / `db.t4g.micro` →
**Acceso público: No** → grupo de seguridad `sg-evertran-db` → nombre inicial de BD: `evertran` → Crear.
Anota el **endpoint** cuando esté "Disponible" (3-8 min).

## 4. Permiso de la app a S3 (rol IAM)
IAM → Roles → el rol de instancia de Beanstalk (`aws-elasticbeanstalk-ec2-role`) → Agregar política en línea:
```json
{
  "Version": "2012-10-17",
  "Statement": [{
    "Effect": "Allow",
    "Action": ["s3:PutObject", "s3:GetObject"],
    "Resource": "arn:aws:s3:::evertran-evidencias-NOMBRE/pdi/*"
  }]
}
```
No hay claves de acceso en el código ni en variables: boto3 usa el rol de la instancia.

## 5. Empaquetar la app
Desde la carpeta del proyecto (los archivos deben quedar en la raíz del zip, junto al `Dockerfile`):
```bash
# Linux / Mac / Git Bash
zip -r evertran.zip . -x "tests/*" "venv/*" "__pycache__/*" "instance/*" ".git/*" "*.db" ".env"
# Windows PowerShell: seleccionar el CONTENIDO de la carpeta -> clic derecho -> Comprimir
```

## 6. Elastic Beanstalk
1. Elastic Beanstalk → Crear aplicación `evertran-cloud` → entorno **Web server**.
2. Plataforma: **Docker** (Amazon Linux 2023, "Docker running on 64bit Amazon Linux 2023").
3. Código: **Cargar su código** → `evertran.zip`.
4. Preajustes: **Instancia única** (más barato, ideal para la primera carga) o *Alta disponibilidad* para mostrar balanceador.
5. Acceso al servicio: perfil de instancia `aws-elasticbeanstalk-ec2-role` (o `LabInstanceProfile`).
6. Redes: VPC por defecto, subredes públicas, grupo de seguridad `sg-evertran-app`.
7. **Propiedades del entorno** (Configuración → Actualizaciones, monitoreo y registro):

| Clave | Valor |
|---|---|
| APP_ENV | production |
| SECRET_KEY | (la que generaste) |
| DATABASE_URL | postgresql://evertran:CLAVE@ENDPOINT-RDS:5432/evertran |
| S3_BUCKET | evertran-evidencias-NOMBRE |
| AWS_REGION | us-east-1 |
| SEED_ON_START | 1 |
| DEMO_PASSWORD | (una clave tuya) |
| SESSION_COOKIE_SECURE | 0 (pasar a 1 cuando tengas HTTPS) |

8. Si usaste balanceador: Configuración → Balanceador → proceso por defecto → **ruta de chequeo de salud: `/health`**.
9. Enviar. Espera el estado **Ok** (verde, 5-10 min).

## 7. Verificación (esto también son tus capturas para el informe)
- Abre la URL del entorno → `/health` debe responder `{"db":"ok","status":"ok"}`.
- Inicia sesión con `admin` y tu DEMO_PASSWORD. Prueba cada rol.
- PDI → registra una inspección con foto → S3 → bucket → carpeta `pdi/` debe mostrar el objeto.
- Despachos → detalle → "Descargar GRT (PDF)".
- Bitácora → debe listar tus acciones.
- CloudWatch → Log groups → `/aws/elasticbeanstalk/.../` para logs de la app.

## 8. Después de la primera carga
Cambia `SEED_ON_START` a **0** (Configuración → Propiedades) para no volver a ejecutar el seed.
Con 2 o más instancias, deja el seed apagado: arrancarían a la vez.

## 9. HTTPS (opcional, sube la nota en seguridad)
Route 53/dominio propio → ACM (certificado) → listener 443 del balanceador → `SESSION_COOKIE_SECURE=1`.

## 9B. Mapa, simulación y GPS en la nube
- El mapa y la simulación cargan mosaicos de OpenStreetMap y rutas de OSRM **desde el navegador del usuario**: no necesitan salida a internet desde el servidor, pero sí desde el cliente.
- **Compartir ubicación (GPS) solo funciona con HTTPS** (los navegadores lo exigen). Sin el paso 9, el mapa seguirá mostrando la posición estimada, pero no la del celular.
- Con HTTPS activo, deja `SESSION_COOKIE_SECURE=1`.
- La simulación (`/simulacion`) no escribe en la base de datos: es seguro usarla en la demostración.
- Si la app recibe mucho tráfico, usa un proveedor de mosaicos propio o de pago (ver `static/mapa.js` y `static/simulacion.js`).

## 10. Alternativa rápida: una sola EC2 con Docker
EC2 t3.micro Amazon Linux 2023, SG con puerto 80, rol con la política S3:
```bash
sudo dnf install -y docker git && sudo systemctl enable --now docker
# subir el proyecto (scp o git clone), luego dentro de la carpeta:
sudo docker build -t evertran .
sudo docker run -d --restart always -p 80:8000 --env-file .env evertran
```

## 11. Costos y limpieza (IMPORTANTE)
Al terminar de exponer, **elimina**: entorno de Elastic Beanstalk, instancia RDS (sin snapshot final si no la necesitas)
y bucket S3. Un balanceador y RDS siguen cobrando aunque nadie use la app.

## Problemas frecuentes
| Síntoma | Causa probable |
|---|---|
| 502 / entorno en rojo | Falta una variable o `DATABASE_URL` mal escrita; revisa Logs → Última 100 líneas |
| `RuntimeError: Define ... SECRET_KEY` | Falta `SECRET_KEY` con `APP_ENV=production` |
| Timeout hacia la BD | `sg-evertran-db` no permite 5432 desde `sg-evertran-app`, o RDS en otra VPC |
| No inicia sesión por HTTP | `SESSION_COOKIE_SECURE` debe ser 0 si no hay HTTPS |
| Subida de foto falla (AccessDenied) | Política S3 no adjunta al rol de la instancia, o nombre de bucket distinto |
