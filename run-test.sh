#!/usr/bin/env bash
set -Eeuo pipefail

S3_INPUT_URI="${1:-}"
S3_RESULT_URI="${2:-}"
BUILD_ID="${3:-manual}"

REGION="${AWS_REGION:-ap-southeast-1}"
if [[ -z "${JMETER_IMAGE:-}" && -z "${AWS_ACCOUNT_ID:-}" ]]; then
  echo "[ERROR] Set JMETER_IMAGE, or set AWS_ACCOUNT_ID to build the default ECR image name." >&2
  exit 1
fi
IMAGE="${JMETER_IMAGE:-${AWS_ACCOUNT_ID:-}.dkr.ecr.${REGION}.amazonaws.com/jmeter-loadtest:latest}"
CONTAINER_NAME="jmeter-loadtest"
JOB_DIR="/opt/jmeter/jobs/${BUILD_ID}"
ENV_FILE="${JOB_DIR}/runtime.env"
LOG_DIR="/var/log/jmeter"
LOG_FILE="${LOG_DIR}/${BUILD_ID}.log"
WATCHDOG_PID=""
WATCHDOG_SLEEP_PID=""

cleanup() {
    rc=$?
    set +e

    if [ -n "${WATCHDOG_SLEEP_PID:-}" ]; then
        kill "${WATCHDOG_SLEEP_PID}" >/dev/null 2>&1 || true
        wait "${WATCHDOG_SLEEP_PID}" >/dev/null 2>&1 || true
        WATCHDOG_SLEEP_PID=""
    fi

    if [ -n "${WATCHDOG_PID:-}" ]; then
        kill "${WATCHDOG_PID}" >/dev/null 2>&1 || true
        wait "${WATCHDOG_PID}" >/dev/null 2>&1 || true
        WATCHDOG_PID=""
    fi

    docker stop -t 120 "${CONTAINER_NAME}" >/dev/null 2>&1 || true
    docker rm -f "${CONTAINER_NAME}" >/dev/null 2>&1 || true
    rm -f "${ENV_FILE}" >/dev/null 2>&1 || true
    rm -rf "${JOB_DIR}" >/dev/null 2>&1 || true
    docker container prune -f >/dev/null 2>&1 || true

    set -e
    exit "${rc}"
}

trap cleanup EXIT INT TERM HUP

if [ -z "${S3_INPUT_URI}" ] || [ -z "${S3_RESULT_URI}" ]; then
    echo "Usage: $0 <S3_INPUT_URI> <S3_RESULT_URI> <BUILD_ID>"
    exit 2
fi

mkdir -p "${JOB_DIR}" "${LOG_DIR}"
chmod 750 "${JOB_DIR}" "${LOG_DIR}"

aws s3 cp "${S3_INPUT_URI}/runtime.env" "${ENV_FILE}" --region "${REGION}" --only-show-errors
chmod 600 "${ENV_FILE}"

# Load test duration on the EC2 host for the independent hard-runtime watchdog.
set -a
# shellcheck disable=SC1090
source "${ENV_FILE}"
set +a

RAMP_UP="${RAMP_UP:-0}"
DURATION="${DURATION:-300}"
HARD_RUNTIME_GRACE_SECONDS="${HARD_RUNTIME_GRACE_SECONDS:-900}"
HARD_RUNTIME_SECONDS=$((DURATION + RAMP_UP + HARD_RUNTIME_GRACE_SECONDS))

{
    printf 'S3_INPUT_URI=%s\n' "${S3_INPUT_URI}"
    printf 'S3_RESULT_URI=%s\n' "${S3_RESULT_URI}"
    printf 'POSTMAN_COLLECTION=collection.json\n'
    printf 'POSTMAN_ENVIRONMENT=environment.json\n'
    printf 'CLIENT_CERT=client.crt\n'
    printf 'CLIENT_KEY=client.key\n'
} >> "${ENV_FILE}"

aws ecr get-login-password --region "${REGION}" \
  | docker login --username AWS --password-stdin "${IMAGE%%/*}" >/dev/null

docker pull "${IMAGE}" >/dev/null
docker rm -f "${CONTAINER_NAME}" >/dev/null 2>&1 || true

cat <<INFO
============================================================
Starting EC2 JMeter Container
============================================================
Image          : ${IMAGE}
Input          : ${S3_INPUT_URI}
Results        : ${S3_RESULT_URI}
CPU limit      : 16
Memory limit   : 60 GiB
Network mode   : host
nofile         : 131072
Hard watchdog  : ${HARD_RUNTIME_SECONDS} sec
Log            : ${LOG_FILE}
============================================================
INFO

# EC2-side watchdog: even if Jenkins is aborted/disconnected, do not allow
# an orphaned JMeter container to run forever.
#
# Track the timer separately. Killing only a background subshell can leave
# its child `sleep` orphaned; under SSM that can keep the command InProgress
# even after Docker/JMeter has completed.
sleep "${HARD_RUNTIME_SECONDS}" &
WATCHDOG_SLEEP_PID=$!

watchdog_monitor() {
    if ! wait "${WATCHDOG_SLEEP_PID}" 2>/dev/null; then
        # Normal completion path: timer was cancelled after JMeter finished.
        return 0
    fi

    if docker inspect -f '{{.State.Running}}' "${CONTAINER_NAME}" 2>/dev/null | grep -q '^true$'; then
        echo "[watchdog] Hard runtime reached; stopping ${CONTAINER_NAME}."
        docker stop -t 120 "${CONTAINER_NAME}" >/dev/null 2>&1 || true
        sleep 5
        docker rm -f "${CONTAINER_NAME}" >/dev/null 2>&1 || true
    fi
}

watchdog_monitor &
WATCHDOG_PID=$!

set +e
docker run --rm \
    --name "${CONTAINER_NAME}" \
    --init \
    --network host \
    --cpus 16 \
    --memory 60g \
    --memory-swap 60g \
    --ulimit nofile=131072:131072 \
    --env-file "${ENV_FILE}" \
    "${IMAGE}" 2>&1 | tee "${LOG_FILE}"
DOCKER_EXIT=${PIPESTATUS[0]}
set -e

# JMeter finished. Cancel/reap the watchdog timer first, then the monitor.
# This prevents any orphaned sleep from holding the SSM session open.
if [ -n "${WATCHDOG_SLEEP_PID:-}" ]; then
    kill "${WATCHDOG_SLEEP_PID}" >/dev/null 2>&1 || true
    wait "${WATCHDOG_SLEEP_PID}" >/dev/null 2>&1 || true
    WATCHDOG_SLEEP_PID=""
fi

if [ -n "${WATCHDOG_PID:-}" ]; then
    kill "${WATCHDOG_PID}" >/dev/null 2>&1 || true
    wait "${WATCHDOG_PID}" >/dev/null 2>&1 || true
    WATCHDOG_PID=""
fi

rm -f "${ENV_FILE}"

if [ "${DOCKER_EXIT}" -ne 0 ]; then
    echo "JMeter container failed with exit code ${DOCKER_EXIT}."
    exit "${DOCKER_EXIT}"
fi

echo "JMeter container completed successfully."
