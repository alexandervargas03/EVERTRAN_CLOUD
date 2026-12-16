"""
Almacenamiento de evidencias (fotos de PDI).

- Si existe la variable S3_BUCKET, se sube a Amazon S3 (boto3). En AWS las
  credenciales vienen del rol IAM de la instancia/tarea: no hay claves en el código.
- Si no, se guarda en static/uploads (desarrollo local y pruebas).
"""
import os
import uuid

from werkzeug.utils import secure_filename

EXTENSIONES_PERMITIDAS = {"jpg", "jpeg", "png", "webp"}


def extension_valida(nombre):
    return "." in nombre and nombre.rsplit(".", 1)[1].lower() in EXTENSIONES_PERMITIDAS


def guardar_foto(archivo, carpeta_local):
    """Devuelve la URL/ruta de la foto guardada, o None si no se envió archivo."""

    if not archivo or not archivo.filename:
        return None

    if not extension_valida(archivo.filename):
        raise ValueError("La foto debe ser JPG, PNG o WEBP.")

    nombre = f"{uuid.uuid4().hex}_{secure_filename(archivo.filename)}"
    bucket = os.environ.get("S3_BUCKET")

    if bucket:
        import boto3

        region = os.environ.get("AWS_REGION", "us-east-1")
        clave = f"pdi/{nombre}"

        boto3.client("s3", region_name=region).upload_fileobj(
            archivo,
            bucket,
            clave,
            ExtraArgs={"ContentType": archivo.mimetype or "image/jpeg"}
        )

        # El bucket es privado: se sirve mediante URL prefirmada (ver app.py)
        return f"s3://{bucket}/{clave}"

    os.makedirs(carpeta_local, exist_ok=True)
    archivo.save(os.path.join(carpeta_local, nombre))

    return f"/static/uploads/{nombre}"


def url_visible(foto_url, expira=600):
    """URL que el navegador puede abrir (prefirma las de S3)."""

    if not foto_url:
        return None

    if foto_url.startswith("s3://"):
        import boto3

        bucket, clave = foto_url[5:].split("/", 1)
        region = os.environ.get("AWS_REGION", "us-east-1")

        return boto3.client("s3", region_name=region).generate_presigned_url(
            "get_object",
            Params={"Bucket": bucket, "Key": clave},
            ExpiresIn=expira
        )

    return foto_url
