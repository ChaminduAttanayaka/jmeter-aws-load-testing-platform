# syntax=docker/dockerfile:1
ARG JMETER_VERSION=5.6.3

FROM alpine:3.23 AS jmeter-dist
ARG JMETER_VERSION
RUN apk add --no-cache ca-certificates wget tar \
    && wget -q "https://archive.apache.org/dist/jmeter/binaries/apache-jmeter-${JMETER_VERSION}.tgz" -O /tmp/jmeter.tgz \
    && mkdir -p /opt \
    && tar -xzf /tmp/jmeter.tgz -C /opt \
    && rm -f /tmp/jmeter.tgz

FROM eclipse-temurin:17-jre-alpine-3.23
ARG JMETER_VERSION=5.6.3
ARG JMETER_HOME=/opt/apache-jmeter-${JMETER_VERSION}

ENV JMETER_HOME=${JMETER_HOME}
ENV PATH="${JMETER_HOME}/bin:${PATH}"
ENV AWS_DEFAULT_REGION=ap-southeast-1
ENV PYTHONUNBUFFERED=1
ENV JVM_ARGS="-Djava.awt.headless=true -Djava.util.prefs.userRoot=/tmp/.java -Djava.io.tmpdir=/tmp"
ENV HEAP="-Xms8g -Xmx48g -XX:MaxMetaspaceSize=1g -XX:+UseG1GC -XX:MaxGCPauseMillis=200 -XX:+UseStringDeduplication"

RUN apk add --no-cache \
        aws-cli \
        bash \
        ca-certificates \
        openssl \
        python3 \
    && update-ca-certificates

COPY --from=jmeter-dist /opt/apache-jmeter-${JMETER_VERSION} ${JMETER_HOME}
RUN mkdir -p /scripts /test/input /test/output /test/output/report

COPY scripts/prepare-test.py /scripts/prepare-test.py
COPY scripts/generate-report.py /scripts/generate-report.py
COPY scripts/auth0-token.py /scripts/auth0-token.py
COPY entrypoint.sh /entrypoint.sh

RUN chmod 755 /entrypoint.sh /scripts/prepare-test.py /scripts/generate-report.py /scripts/auth0-token.py \
    && java -version \
    && python3 --version \
    && aws --version \
    && openssl version \
    && command -v keytool >/dev/null \
    && jmeter --version

ENV THREADS=1
ENV RAMP_UP=1
ENV DURATION=20
ENV THROUGHPUT_RPM=0
ENV USE_CLIENT_CERT=false
ENV HOST_EXT=""
ENV HOST_INT=""
ENV POSTMAN_COLLECTION=collection.json
ENV POSTMAN_ENVIRONMENT=environment.json
ENV CLIENT_CERT=client.crt
ENV CLIENT_KEY=client.key
ENV S3_INPUT_URI=""
ENV S3_RESULT_URI=""

WORKDIR /test
ENTRYPOINT ["/entrypoint.sh"]
