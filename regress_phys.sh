#!/usr/bin/env bash
# 两轮共用样本、输出目录和失败处理，物理开关同时传给导出和装配。
set -euo pipefail
exec bash "$(dirname -- "${BASH_SOURCE[0]}")/regress_nophys.sh" --physics "$@"
