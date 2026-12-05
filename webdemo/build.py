"""组装在线演示静态站点。

用法: python webdemo/build.py <输出目录>

产出:
  index.html / style.css / app.js / glue.py / props_fits.json / icon.png
  wheels/flowturbine-0.1.0-py3-none-any.whl（本地构建）
  wheels/fluids-1.3.0-py3-none-any.whl（PyPI 下载）
"""

import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)


def main() -> None:
    dist = os.path.abspath(sys.argv[1])
    os.makedirs(dist, exist_ok=True)
    tmp = tempfile.mkdtemp(prefix="flowturbine-webdemo-")
    try:
        # 1) 静态文件
        for name in ("index.html", "style.css", "app.js", "glue.py",
                     "props_fits.json"):
            shutil.copy2(os.path.join(HERE, name), dist)
        shutil.copy2(os.path.join(ROOT, "src/flowturbine/gui/assets/icon.png"),
                     os.path.join(dist, "icon.png"))
        # 2) flowturbine wheel（纯 Python，本地构建）
        subprocess.run([sys.executable, "-m", "pip", "wheel", ROOT,
                        "--no-deps", "-w", tmp, "-q"], check=True)
        # 3) fluids wheel（纯 Python）
        subprocess.run([sys.executable, "-m", "pip", "download", "fluids",
                        "--no-deps", "-d", tmp, "-q"], check=True)
        wheels_dir = os.path.join(dist, "wheels")
        os.makedirs(wheels_dir, exist_ok=True)
        for f in os.listdir(tmp):
            if f.endswith(".whl"):
                shutil.copy2(os.path.join(tmp, f), wheels_dir)
                print("wheel:", f)
        total = sum(os.path.getsize(os.path.join(dp, f))
                    for dp, _, fs_ in os.walk(dist) for f in fs_)
        n_files = sum(len(fs_) for _, _, fs_ in os.walk(dist))
        print(f"完成: {dist}（{n_files} 个文件, {total / 1e6:.1f} MB）")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
