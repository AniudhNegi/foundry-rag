FROM mcr.microsoft.com/azurelinux/base/core@sha256:3d80808f5246bec33b0ba1c13c11ae5639fb322520b4781a8ca8e061e3817cf9 AS base
RUN tdnf -y --disablerepo='*' --enablerepo=azurelinux-official-base upgrade \
    && tdnf -y --disablerepo='*' --enablerepo=azurelinux-official-base install python3 libstdc++ expat-2.10.0-3.azl3 expat-libs-2.10.0-3.azl3 libpcre2-8-0-10.49-1.azl3 \
    && tdnf clean all
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONPATH=/opt/deps
COPY --chmod=0444 foundry-t22.pyz /app/foundry-t22.pyz

FROM base AS builder
RUN tdnf -y --disablerepo='*' --enablerepo=azurelinux-official-base install python3-pip-24.2-12.azl3 \
    && tdnf clean all

FROM builder AS service-deps
RUN python3 -c "from zipfile import ZipFile; from pathlib import Path; z = ZipFile('foundry-t22.pyz'); names = ('requirements-browser.txt', 'requirements-entra.txt', 'requirements-ingestion.txt'); [Path('/tmp', n).write_bytes(z.read(n)) for n in names]" \
    && python3 -m pip install --no-cache-dir --only-binary=:all: --target /opt/deps -r /tmp/requirements-browser.txt -r /tmp/requirements-entra.txt -r /tmp/requirements-ingestion.txt

FROM builder AS reranker-deps
RUN python3 -m pip install --no-cache-dir --only-binary=:all: --target /opt/deps numpy==2.2.6 onnxruntime==1.23.2 tokenizers==0.22.1

FROM base AS service
COPY --from=service-deps /opt/deps /opt/deps
USER 10001:10001

FROM service AS api
ENV FOUNDRY_API_LISTEN=0.0.0.0
ENTRYPOINT ["python3", "/app/foundry-t22.pyz", "api"]

FROM service AS worker
ENTRYPOINT ["python3", "/app/foundry-t22.pyz", "worker"]
CMD ["consume"]

FROM base AS reranker
COPY --from=reranker-deps /opt/deps /opt/deps
RUN install -d -m 0755 /models
COPY --chmod=0444 --chown=10001:10001 model.onnx tokenizer.json /models/
USER 10001:10001
ENTRYPOINT ["python3", "/app/foundry-t22.pyz", "reranker"]
