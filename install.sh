#!/usr/bin/env bash
set -euo pipefail

SKILL_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SKILL_NAME="auto-screen-record"

echo "============================================================"
echo "  安装 AI 自动精装录屏 Skill: ${SKILL_NAME}"
echo "  所在目录: ${SKILL_DIR}"
echo "============================================================"

if ! command -v ffmpeg >/dev/null 2>&1; then
  echo "❌ 未检测到 ffmpeg，请先运行: brew install ffmpeg"
  exit 1
fi
echo "✅ ffmpeg 已就绪: $(command -v ffmpeg)"

READY_PY=""
for cand in "${SKILL_DIR}/.venv/bin/python" "$(command -v python3 || true)" "/opt/homebrew/bin/python3" "/usr/bin/python3"; do
  if [[ -n "$cand" && -x "$cand" ]]; then
    if "$cand" -c "import playwright, PIL, numpy, cv2, scipy" >/dev/null 2>&1; then
      READY_PY="$cand"
      break
    fi
  fi
done

if [[ -z "$READY_PY" ]]; then
  echo "📦 当前 Python 缺少必要依赖，正在本目录创建隔离虚拟环境 (.venv) 并安装依赖..."
  python3 -m venv "${SKILL_DIR}/.venv"
  "${SKILL_DIR}/.venv/bin/pip" install --upgrade pip >/dev/null
  "${SKILL_DIR}/.venv/bin/pip" install -r "${SKILL_DIR}/requirements.txt"
  READY_PY="${SKILL_DIR}/.venv/bin/python"
else
  echo "✅ Python 全部依赖 (playwright / Pillow / numpy / opencv-python / scipy) 已就绪: ${READY_PY}"
fi

# Check local Chrome or Playwright Chromium
if [[ ! -d "/Applications/Google Chrome.app" ]]; then
  echo "ℹ️  未检测到 /Applications/Google Chrome.app，正在通过 Playwright 安装 Chromium..."
  "${READY_PY}" -m playwright install chromium
else
  echo "✅ 检测到本机 Google Chrome，可直接复用免重复下载浏览器。"
fi

chmod +x "${SKILL_DIR}/record.py"
mkdir -p "${HOME}/.agents/skills"
ln -sfn "${SKILL_DIR}" "${HOME}/.agents/skills/${SKILL_NAME}"
echo "✅ 已注册全局 Skill 软链: ${HOME}/.agents/skills/${SKILL_NAME} -> ${SKILL_DIR}"
echo "🎉 安装完成！试跑示例："
echo "   ${READY_PY} ${SKILL_DIR}/record.py web --script ${SKILL_DIR}/examples/demo_web.json --out ${SKILL_DIR}/output/demo_4x3.mp4"
