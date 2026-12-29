#!/usr/bin/env bash
# bash regress_nophys.sh [model.pmx ...]，无参数沿用原四个样本。
set -euo pipefail
repo=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
mode=nophys
flags=()
if [[ ${1:-} == --physics ]]; then
  mode=phys
  flags=(--physics)
  shift
fi
if (( $# == 0 )); then
  set -- \
    "D:/Backup/Downloads/茜特拉莉皮肤_by_原神_3107c8dfe7f23e08298df9d4d577b7de/茜特拉莉_夏日改.pmx" \
    "D:/Backup/Downloads/瓦雷莎_by_原神_c8d072042bcb97ad2cf6ef698ebdbc62/瓦雷莎.pmx" \
    "D:/Backup/Documents/林尼.pmx" \
    "C:/Users/Administrator/Documents/Qoder/2026-11-01-bbf139b8/Temp/spec119/香菱_无附属骨/香菱_无附属骨.pmx"
fi
log="$repo/regression_$mode.log"
: > "$log"
for src in "$@"; do
  path=${src//\\//}
  name=${path##*/}
  stem=${name%.*}
  # 装配目录取文件名，传目录会让导出和装配选中不同的模型。
  if [[ $name != *.[Pp][Mm][Xx] || -z $stem || -d $src ]]; then
    echo "Expected a PMX file: $src" | tee -a "$log" >&2
    exit 2
  fi
  echo "===== $stem ($mode) =====" | tee -a "$log"
  # 不截断错误输出。任一步失败，pipefail 使脚本立即返回失败码，不能装配旧产物。
  python "$repo/tools/run_model.py" "$src" "${flags[@]}" 2>&1 | tee -a "$log"
  # 复用 Python 的产物根覆盖设置，默认保留本轮 Max 现场。
  python "$repo/tools/obj_run.py" "${MMD2MAX_APP_DIR:-$repo}/test_runs/$stem" \
    "$stem" --shot "${flags[@]}" 2>&1 | tee -a "$log"
done
echo "ALL DONE" | tee -a "$log"
