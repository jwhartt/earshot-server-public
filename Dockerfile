# Use the supported Alpine branch and refresh its security packages at build time.
FROM python:3.12-alpine3.24
RUN apk upgrade --no-cache \
 && apk add --no-cache 'ffmpeg>=8.1.4-r0' ca-certificates 'libxml2>=2.13.9-r5' \
 && ffprobe -version
# Earshot uses the standard library only; remove unused installer and bootstrap wheels.
RUN python -m pip uninstall --yes pip \
 && rm -rf /usr/local/lib/python3.12/ensurepip \
 && python -c "import importlib.util; assert all(importlib.util.find_spec(m) is None for m in ('pip', 'ensurepip'))"
RUN addgroup -g 10001 earshot \
 && adduser -D -H -u 10001 -G earshot earshot \
 && mkdir -p /data && chown 10001:10001 /data && chmod 0700 /data
WORKDIR /app
COPY earshot ./earshot
# Code is owned by root and read-only for the app user, whatever permissions the build host's files had.
RUN chown -R root:root /app/earshot && chmod -R u=rwX,go=rX /app/earshot
ENV HOST=0.0.0.0 LIBRARY_DIR=/audiobooks DATA_DIR=/data PORT=8484 PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
USER 10001:10001
EXPOSE 8484
HEALTHCHECK --interval=60s --timeout=5s CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8484/api/health')"
CMD ["python", "-m", "earshot"]
