FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt /app/requirements.txt
COPY miniapp/requirements-max.txt /app/requirements-max.txt
RUN pip install --no-cache-dir -r requirements.txt -r requirements-max.txt \
    && useradd --create-home --uid 10001 miniapp
COPY appeal_generator.py appeal_templates.yaml /app/
COPY privacy.py PRIVACY_POLICY.md DATA_PROCESSING_CONSENT.md USER_AGREEMENT.md /app/
COPY miniapp/__init__.py miniapp/server.py miniapp/max_auth.py miniapp/max_server.py /app/miniapp/
COPY miniapp/static/ /app/miniapp/static/
USER miniapp
EXPOSE 8766
# One worker is required: sessions and short-lived documents live in memory.
# No access-logfile: secret document URLs must not appear in access logs.
CMD ["gunicorn", "--bind", "0.0.0.0:8766", "--workers", "1", "--threads", "4", "--timeout", "30", "--worker-tmp-dir", "/tmp", "miniapp.max_server:create_app()"]
