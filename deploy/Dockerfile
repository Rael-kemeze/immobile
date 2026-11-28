# A placer a la RACINE du projet (a cote de services/ et webapp/)
FROM python:3.12-slim
WORKDIR /app
COPY requirements_server.txt .
RUN pip install --no-cache-dir -r requirements_server.txt
COPY services ./services
COPY webapp ./webapp
ENV PORT=8080
# 1 seul processus (les limites d'essais sont gardees en memoire), plusieurs fils
CMD gunicorn webapp.app:app --bind 0.0.0.0:${PORT} --workers 1 --threads 8 --timeout 120
