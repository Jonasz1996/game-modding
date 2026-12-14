FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1
RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg libsndfile1 libvorbis0a libogg0 tzdata && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY vendor/fh6synth/ /app/tools/fh6synth/
COPY vendor/universal-radio/ /app/vendor/universal-radio/
COPY vendor/python_fsb5/ /app/vendor/python_fsb5/
COPY plugins/ /app/plugins/
COPY app.py .
COPY ui/ /app/ui/
COPY reshade/ /app/reshade/
RUN useradd -m -u 10001 app && chown -R app:app /app
# testronde 2 punt 3: de entrypoint maakt /data schrijfbaar voor app (10001) en draait de app daarna zonder root
COPY --chmod=755 docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh
ENTRYPOINT ["/usr/local/bin/docker-entrypoint.sh"]
# webcheck 9: versie/commit zichtbaar in de UI (docker compose geeft MODLAB_VERSION door, zie README)
ARG MODLAB_VERSION=
ENV MODLAB_VERSION=${MODLAB_VERSION}
CMD ["uvicorn","app:app","--host","0.0.0.0","--port","8000"]
