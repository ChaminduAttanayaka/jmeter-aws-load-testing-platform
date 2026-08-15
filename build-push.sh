#!/usr/bin/env bash
set -Eeuo pipefail
REGION="${AWS_REGION:-us-east-1}"
IMAGE="${JMETER_IMAGE:?Set JMETER_IMAGE, e.g. 123456789012.dkr.ecr.us-east-1.amazonaws.com/jmeter-loadtest:latest}"
PLATFORM="${PLATFORM:-linux/amd64}"

aws ecr get-login-password --region "${REGION}" \
  | docker login --username AWS --password-stdin "${IMAGE%%/*}"

docker buildx build --platform "${PLATFORM}" --tag "${IMAGE}" --push .
echo "Pushed ${IMAGE} for ${PLATFORM}"
