FROM python:3.12-slim
RUN useradd --create-home --uid 10002 mock && mkdir -p /data && chown mock /data
COPY mock_kannel.py /app/mock_kannel.py
USER mock
EXPOSE 13013 13014 13015 13080
HEALTHCHECK --interval=10s --timeout=3s --retries=3 \
    CMD python -c "import urllib.request,sys; urllib.request.urlopen('http://127.0.0.1:13080/healthz', timeout=2)" || exit 1
CMD ["python", "-u", "/app/mock_kannel.py"]
