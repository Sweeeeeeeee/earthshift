FROM debian:trixie-slim AS native-build
WORKDIR /native
RUN apt-get update && apt-get install -y --no-install-recommends g++ && rm -rf /var/lib/apt/lists/*
COPY native/ ./
RUN g++ -std=c++20 -O3 -shared -fPIC native.cpp -o libearth.so
RUN g++ -std=c++20 -O3 -shared -fPIC -fno-gnu-unique blaze.cpp -o libblaze.so

FROM python:3.13-slim-trixie

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 EARTHSHIFT_REQUIRE_NATIVE=1
WORKDIR /app
RUN apt-get update \
    && apt-get install -y --no-install-recommends stockfish fairy-stockfish \
    && rm -rf /var/lib/apt/lists/* \
    && mkdir /data \
    && chown nobody:nogroup /data
COPY requirements.txt .
RUN pip install --no-cache-dir --require-hashes -r requirements.txt
COPY server.py game.py earthshift.py earth_engine.py earth_model.json native_engine.py ./
COPY --from=native-build /native/libearth.so /native/libblaze.so ./
COPY site/ ./site/
RUN chmod 0444 *.py earth_model.json site/* && chmod 0555 site
USER nobody
EXPOSE 8080
HEALTHCHECK --interval=15s --timeout=3s --start-period=15s \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/health', timeout=2)"
CMD ["python", "server.py"]
