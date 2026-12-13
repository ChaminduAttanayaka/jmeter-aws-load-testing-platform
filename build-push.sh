#!/usr/bin/env bash
set -Eeuo pipefail
REGION="${AWS_REGION:-ap-southeast-1}"
if [[ -z "${JMETER_IMAGE:-}" && -z "${AWS_ACCOUNT_ID:-}" ]]; then
  echo "[ERROR] Set JMETER_IMAGE, or set AWS_ACCOUNT_ID to build the default ECR image name." >&2
  exit 1
fi
IMAGE="${JMETER_IMAGE:-${AWS_ACCOUNT_ID:-}.dkr.ecr.${REGION}.amazonaws.com/jmeter-loadtest:latest}"
PLATFORM="${PLATFORM:-linux/amd64}"

aws ecr get-login-password --region "${REGION}" \
  | docker login --username AWS --password-stdin "${IMAGE%%/*}"

docker buildx build --platform "${PLATFORM}" --tag "${IMAGE}" --push .
echo "Pushed ${IMAGE} for ${PLATFORM}"
