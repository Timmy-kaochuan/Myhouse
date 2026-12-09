#!/usr/bin/env bash
# 沙箱重置后一键恢复 FlowTurbine 开发环境。
# 前提：/workspace 已通过 git fetch + reset --hard 恢复到仓库最新代码。
set -e
cd "$(dirname "$0")/.."

# 1. git 身份（提交/推送用）
git config user.name "Timmy-kaochuan" || true
git config user.email "Timmy-kaochuan@users.noreply.github.com" || true

# 2. Qt offscreen 系统库（GUI 冒烟测试/截图用）
if ! dpkg -s libegl1 >/dev/null 2>&1; then
    echo "[setup] 安装 Qt 系统库..."
    apt-get update -qq
    apt-get install -y -qq libegl1 libgl1 libxkbcommon0 libfontconfig1 libdbus-1-3
fi

# 3. Python 虚拟环境 + 依赖
if [ ! -x venv312/bin/python ]; then
    echo "[setup] 创建 venv312 并安装依赖（首次约 2-3 分钟）..."
    python3.12 -m venv venv312
    venv312/bin/pip install -q -e ".[dev]" PySide6
fi
venv312/bin/python -c "import PySide6, CoolProp, pytest; print('deps ok')"

echo "[setup] sandbox ready"
