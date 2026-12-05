# -*- mode: python ; coding: utf-8 -*-
"""FlowTurbine PyInstaller 打包配置（单文件模式）。

构建（在目标平台本机执行，产物仅适用于当前操作系统）::

    python -m PyInstaller --noconfirm flowturbine.spec

产物: dist/flowturbine（单文件可执行程序，免安装 Python 环境）。
"""

from PyInstaller.utils.hooks import collect_data_files

datas = collect_data_files("fluids")  # fluids 的 data/ 数据目录

a = Analysis(
    ["src/flowturbine/app.py"],
    pathex=["src"],
    binaries=[],
    datas=datas,
    hiddenimports=[],
    hookspath=[],
    runtime_hooks=[],
    excludes=[
        "matplotlib",      # GUI 尚未使用，减小体积
        "tkinter",
        "PyQt5", "PyQt6", "qtpy",
        "IPython", "pytest", "pandas",
        # 打包机环境若装有深度学习库，明确排除避免误收（exe 体积暴涨）
        "torch", "torchvision", "torchaudio",
        "tensorflow", "keras", "transformers",
    ],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="flowturbine",
    debug=False,
    strip=False,
    upx=False,
    runtime_tmpdir=None,
    console=False,  # GUI 程序，Windows 下不弹控制台
    icon="src/flowturbine/gui/assets/icon.ico",  # exe 文件与任务栏图标
)
