FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 \
    QBCLEAN_DATA=/data QBCLEAN_BIND=0.0.0.0 QBCLEAN_ACCESS=password
WORKDIR /app
COPY requirements.lock ./
RUN pip install --no-cache-dir --require-hashes -r requirements.lock
COPY pyproject.toml README.md LICENSE THIRD-PARTY-NOTICES.md ./
COPY qbclean ./qbclean
RUN pip install --no-cache-dir --no-deps . \
    && useradd --uid 10001 --create-home seedharbor \
    && mkdir /data && chown seedharbor:seedharbor /data
USER seedharbor
EXPOSE 8765
VOLUME ["/data"]
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8765/healthz',timeout=3)" || exit 1
CMD ["python", "-m", "qbclean"]
