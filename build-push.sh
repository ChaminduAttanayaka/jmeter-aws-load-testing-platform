#!/usr/bin/env bash
set -Eeuo pipefail
REGION="${AWS_REGION:-ap-southeast-1}"
IMAGE="${JMETER_IMAGE:-${AWS_ACCOUNT_ID}.dkr.ecr.${AWS_REGION}.amazonaws.com/jmeter-loadtest:latest}"
PLATFORM="${PLATFORM:-linux/amd64}"

aws ecr get-login-password --region "${REGION}" \
  | docker login --username AWS --password-stdin "${IMAGE%%/*}"

docker buildx build --platform "${PLATFORM}" --tag "${IMAGE}" --push .
echo "Pushed ${IMAGE} for ${PLATFORM}"
