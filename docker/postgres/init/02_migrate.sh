#!/usr/bin/env bash
# Cố ý không làm gì. Migration chỉ đi qua MỘT đường: service `migrate` của docker-compose chạy
# `python -m scripts.migrate` (cho cả database `interview` và `sealed`) bằng role chủ sở hữu.
# File này giữ lại để thứ tự init (01 tạo role và database) vẫn rõ ràng.
set -euo pipefail
exit 0
