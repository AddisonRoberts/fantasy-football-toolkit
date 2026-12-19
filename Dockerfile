FROM python:3.13-slim

WORKDIR /app
ENV PYTHONPATH=/app/src PYTHONUNBUFFERED=1

# poppler-utils supplies `pdftotext`, used to read ESPN's free-agent page. ESPN has no
# API, so a printed page is the only way that league's ownership can be known — and
# without this binary the web app silently reported zero free agents while the CLI on
# the host, which has poppler, read all 50. Two front ends must not disagree about what
# the data says.
RUN apt-get update  && apt-get install --no-install-recommends -y poppler-utils  && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY src/ ./src/
# League definitions are the source of truth for scoring and ship with the image.
COPY leagues/ ./leagues/

# Rankings exports and the HTTP cache are mounted at runtime (see docker-compose.yml) so
# a new export does not require a rebuild. The FantasyPros key arrives as an env var and
# is never baked into a layer.
VOLUME ["/app/Uploaded-Rankings", "/app/.cache"]

EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=3s --start-period=90s \
  CMD python -c "import urllib.request;urllib.request.urlopen('http://localhost:8080/api/health')"

CMD ["python","-m","uvicorn","web.app:app","--host","0.0.0.0","--port","8080"]
