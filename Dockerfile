FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates tzdata \
    && rm -rf /var/lib/apt/lists/*
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY app.py gitstats.py avatars.py authorship.py repositories.py export_package.py gunicorn.conf.py askpass.sh ./
COPY Dockerfile docker-compose.yaml .dockerignore .gitignore config.example.json README.md LICENSE ./
COPY static ./static
RUN chmod 0755 /app askpass.sh \
    && chmod 0644 app.py gitstats.py avatars.py authorship.py repositories.py export_package.py gunicorn.conf.py \
    && chmod 0644 Dockerfile docker-compose.yaml .dockerignore .gitignore config.example.json README.md LICENSE requirements.txt \
    && chmod -R a+rX static
USER 1000:1000
CMD ["gunicorn", "-c", "/app/gunicorn.conf.py", "app:create_app()"]
