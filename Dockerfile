FROM python:3.12-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016
RUN apt-get update && apt-get upgrade -y \
    && apt-get install -y --no-install-recommends git ca-certificates tzdata \
    && rm -rf /var/lib/apt/lists/*
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt ./
RUN python -m pip install --no-cache-dir --only-binary=:all: pip==26.3.1 \
    && python -m pip install --no-cache-dir --only-binary=:all: -r requirements.txt \
    && python -m pip check \
    && python -m pip uninstall -y pip \
    && rm -rf /usr/local/lib/python3.12/ensurepip
COPY app.py auth.py gitstats.py avatars.py authorship.py repositories.py token_vault.py export_package.py gunicorn.conf.py askpass.sh ./
COPY Dockerfile docker-compose.yaml docker-compose.https.yaml .dockerignore .gitignore config.example.json README.md LICENSE ./
COPY static ./static
COPY templates ./templates
RUN chmod 0755 /app askpass.sh \
    && chmod 0644 app.py auth.py gitstats.py avatars.py authorship.py repositories.py token_vault.py export_package.py gunicorn.conf.py \
    && chmod 0644 Dockerfile docker-compose.yaml docker-compose.https.yaml .dockerignore .gitignore config.example.json README.md LICENSE requirements.txt \
    && chmod -R a+rX static templates
USER 1000:1000
CMD ["gunicorn", "-c", "/app/gunicorn.conf.py", "app:create_app()"]
