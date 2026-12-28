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

python3 -c "import playwright, PIL, numpy" 2>/dev/null || {
  echo "📦 正在安装 Python 依赖 (playwright / Pillow / numpy)..."
  python3 -m pip install -r "${SKILL_DIR}/requirements.txt"
}

chmod +x "${SKILL_DIR}/record.py"
mkdir -p "${HOME}/.agents/skills"
ln -sfn "${SKILL_DIR}" "${HOME}/.agents/skills/${SKILL_NAME}"
echo "✅ 已注册全局 Skill 软链: ${HOME}/.agents/skills/${SKILL_NAME} -> ${SKILL_DIR}"
echo "🎉 安装完成！试跑示例：python3 record.py web --script examples/demo_web.json --out output/demo_4x3.mp4"
