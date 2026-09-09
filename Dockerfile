FROM python:3.13-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 DJANGO_DEBUG=false
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends \
    libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0 fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
RUN useradd --uid 10001 --create-home hms && mkdir /app/staticfiles && chown hms:hms /app/staticfiles
COPY --chown=hms:hms . .
USER hms
EXPOSE 8000
CMD ["gunicorn", "--config", "deploy/gunicorn.conf.py", "hms.wsgi:application"]
