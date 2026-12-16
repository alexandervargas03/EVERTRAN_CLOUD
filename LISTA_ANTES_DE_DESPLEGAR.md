# Lista de verificación antes de subir a la nube

- [ ] `pytest -q tests` pasa (31 pruebas).
- [ ] `docker compose up --build` funciona en tu PC y abre http://localhost:8000 (prueba /health, login, /seguimiento y /simulacion).
- [ ] `SECRET_KEY` generada (no la del compose local).
- [ ] `DEMO_PASSWORD` cambiada; después del primer arranque, `SEED_ON_START=0`.
- [ ] `DATABASE_URL` apunta a RDS (no SQLite).
- [ ] `S3_BUCKET` creado, privado, con política `s3:PutObject/GetObject` sobre `pdi/*`.
- [ ] HTTPS activo y `SESSION_COOKIE_SECURE=1` (necesario para el GPS del celular).
- [ ] Ruta de salud del balanceador: `/health`.
- [ ] Presupuesto/alarma de costos configurado; plan para eliminar RDS, balanceador y entorno al terminar.
