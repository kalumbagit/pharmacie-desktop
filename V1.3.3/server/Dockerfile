FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /srv

COPY pyproject.toml ./
COPY sync_server ./sync_server
RUN pip install --no-cache-dir .

EXPOSE 8000
# Crée / met à jour le schéma, puis démarre l'API.
CMD ["sh", "-c", "python -m sync_server.cli init-db && uvicorn sync_server.api:app --host 0.0.0.0 --port 8000 --proxy-headers"]
