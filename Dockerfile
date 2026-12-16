FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    APP_ENV=production \
    PORT=8000 \
    TZ=America/Lima

# Zona horaria de Lima: las ETA se ingresan en hora local y deben compararse en hora local.
RUN apt-get update \
    && apt-get install -y --no-install-recommends tzdata \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# Usuario sin privilegios
RUN useradd -m appuser && chown -R appuser /app
USER appuser

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request,os;urllib.request.urlopen('http://127.0.0.1:'+os.environ.get('PORT','8000')+'/health')" || exit 1

CMD ["sh", "-c", "if [ \"$SEED_ON_START\" = \"1\" ]; then python seed.py; fi; exec gunicorn app:app --bind 0.0.0.0:${PORT}--workers 2 --threads 4 --timeout 60 --access-logfile - --error-logfile -"]
