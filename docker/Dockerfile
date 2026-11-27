# PostgreSQL 16 + pg_ivm 1.17 (cung phien ban dung trong thuc nghiem muc 1.3.2)
# Build: docker build -t hqtcsdl-pg16-ivm thuc_nghiem/docker
FROM postgres:16

ARG PG_IVM_VERSION=v1.17

RUN set -eux; \
    apt-get update; \
    apt-get install -y --no-install-recommends build-essential git ca-certificates postgresql-server-dev-16; \
    git clone --depth 1 --branch "$PG_IVM_VERSION" https://github.com/sraoss/pg_ivm.git /tmp/pg_ivm; \
    make -C /tmp/pg_ivm USE_PGXS=1; \
    make -C /tmp/pg_ivm USE_PGXS=1 install; \
    rm -rf /tmp/pg_ivm; \
    apt-get purge -y --auto-remove build-essential git postgresql-server-dev-16; \
    rm -rf /var/lib/apt/lists/*

# pg_ivm can duoc nap luc khoi dong server
CMD ["postgres", "-c", "shared_preload_libraries=pg_ivm"]
