#!/bin/bash
# 双击运行：更新用户笔记索引 → 提交 → 推送到 GitHub
cd "$(dirname "$0")" || exit 1

pause() { read -n 1 -s -r -p "按任意键关闭…" || true; echo; }

if command -v python3 >/dev/null 2>&1; then
  PY=python3
elif [ -x /usr/bin/python3 ]; then
  PY=/usr/bin/python3
else
  echo "没有找到 python3，无法运行。"
  pause
  exit 1
fi

echo "① 更新笔记索引…"
"$PY" tools/build-user-index.py

echo
echo "② 准备上传的改动："
git add -A -- ':!.DS_Store' ':!:(glob)**/.DS_Store'
git --no-pager diff --cached --stat | cat

if git diff --cached --quiet; then
  echo "（没有新的文件改动）"
else
  echo
  echo "③ 提交改动…"
  if ! git commit -q -m "note: 更新笔记 $(date '+%Y-%m-%d %H:%M')"; then
    echo "提交失败，请看上面的报错。"
    pause
    exit 1
  fi
fi

echo
echo "④ 推送到 GitHub…"
if git push; then
  echo
  echo "✅ 上传完成！"
else
  echo
  echo "⚠️ 推送失败（可能是网络或登录问题）。改动已保存在本地，稍后再双击一次即可重试。"
  pause
  exit 1
fi

pause
