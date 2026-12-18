FROM ubuntu:26.04 AS build
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates curl g++ libcurl4-openssl-dev make zlib1g-dev \
    && curl --version | grep -w wss
RUN curl -fsSL --retry 3 https://github.com/exaloop/codon/releases/download/v0.20.9/codon-linux-x86_64.tar.gz -o /tmp/codon.tar.gz \
    && echo "0ef21145d26bb16e0667af95e227f5dbb40503be9ab75e8996768dc62a469d46  /tmp/codon.tar.gz" | sha256sum -c - \
    && mkdir /opt/codon && tar -xzf /tmp/codon.tar.gz -C /opt/codon --strip-components=1
ENV PATH="/opt/codon/bin:${PATH}"
WORKDIR /app
COPY Makefile .
COPY botrd botrd
RUN make && mkdir /runtime && cp /opt/codon/lib/codon/libcodonrt.so /opt/codon/lib/codon/libomp.so \
    /opt/codon/lib/codon/libgfortran.so.5 /opt/codon/lib/codon/libquadmath.so.0 /runtime/

FROM build AS test
RUN apt-get update && apt-get install -y --no-install-recommends python3-aiohttp
COPY tests tests
COPY deploy/check_token.py deploy/
RUN make test

FROM ubuntu:26.04
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates libcurl4t64 \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY --from=build /runtime/ /opt/codon/lib/codon/
COPY --from=build /app/target/botrd /app/botrd-bin
COPY botrd/*.json botrd/
ENV DATA_FILE=/data/data.json
VOLUME /data
ENTRYPOINT ["/app/botrd-bin"]
