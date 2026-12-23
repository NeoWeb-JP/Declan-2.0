FROM python:3.15-alpine@sha256:13776e2caf0d34b5e76aedb7cec8682d4912b694e2cfda15ec7391124c1d211b
WORKDIR /app
COPY proxy.py http_server.py security.py .
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD python -c "import http.client; c=http.client.HTTPConnection('127.0.0.1', 8099, timeout=3); c.request('GET', '/'); r=c.getresponse(); c.close(); raise SystemExit(0 if r.status == 403 else 1)"
CMD ["python", "proxy.py"]
