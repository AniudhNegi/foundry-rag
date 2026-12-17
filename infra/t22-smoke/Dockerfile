FROM python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY --chmod=0444 foundry-t22.pyz /app/foundry-t22.pyz
RUN python -c "from zipfile import ZipFile; from pathlib import Path; z = ZipFile('foundry-t22.pyz'); names = ('requirements-browser.txt', 'requirements-entra.txt', 'requirements-ingestion.txt'); [Path('/tmp', n).write_bytes(z.read(n)) for n in names]" \
    && python -m pip install --no-cache-dir --only-binary=:all: -r /tmp/requirements-browser.txt -r /tmp/requirements-entra.txt -r /tmp/requirements-ingestion.txt \
    && rm /tmp/requirements-browser.txt /tmp/requirements-entra.txt /tmp/requirements-ingestion.txt
USER 10001:10001
ENTRYPOINT ["python", "/app/foundry-t22.pyz"]
