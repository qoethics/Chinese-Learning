#!/bin/bash
# 双击运行：自动扫描 user/*/ 里的新笔记并更新各自 index.html
cd "$(dirname "$0")" || exit 1

if command -v python3 >/dev/null 2>&1; then
  PY=python3
elif [ -x /usr/bin/python3 ]; then
  PY=/usr/bin/python3
else
  echo "没有找到 python3，无法运行。"
  read -n 1 -s -r -p "按任意键关闭…"
  exit 1
fi

"$PY" tools/build-user-index.py
echo
read -n 1 -s -r -p "按任意键关闭…" || true
