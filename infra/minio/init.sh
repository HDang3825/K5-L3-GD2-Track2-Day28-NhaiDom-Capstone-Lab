#!/bin/sh
# Tạo bucket; chạy lại không đụng dữ liệu đã có.
set -eu
export MC_HOST_lake="http://${MINIO_ROOT_USER}:${MINIO_ROOT_PASSWORD}@minio:9000"
for bucket in lake artifacts langfuse; do
  mc mb --ignore-existing "lake/${bucket}"
done
