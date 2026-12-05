"""组装在线演示静态站点。

用法: python webdemo/build.py <输出目录>

产出:
  index.html / style.css / app.js / glue.py / props_fits.json / icon.png
  wheels/flowturbine-0.1.0-py3-none-any.whl（本地构建）
  wheels/fluids-1.3.0-py3-none-any.whl（PyPI 下载）
  pyodide/ — Pyodide 运行时 + numpy/scipy/libopenblas 运行包（全量
  本地化，浏览器不访问外部 CDN；缓存于系统临时目录 pyodide_vendor/）
"""

import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

PYODIDE_VERSION = "0.28.3"
PYODIDE_TGZ = (f"https://registry.npmmirror.com/pyodide/-/pyodide-{PYODIDE_VERSION}.tgz",
               f"https://registry.npmjs.org/pyodide/-/pyodide-{PYODIDE_VERSION}.tgz")
PYODIDE_CORE = ("pyodide.js", "pyodide.asm.js", "pyodide.asm.wasm",
                "python_stdlib.zip", "pyodide-lock.json")
PYODIDE_PACKAGES = (
    "numpy-2.2.5-cp313-cp313-pyodide_2025_0_wasm32.whl",
    "scipy-1.14.1-cp313-cp313-pyodide_2025_0_wasm32.whl",
    "libopenblas-0.3.26.zip",
)
PKG_URL = f"https://cdn.jsdelivr.net/pyodide/v{PYODIDE_VERSION}/full/"


def _cache_dir() -> str:
    d = os.path.join(tempfile.gettempdir(), "pyodide_vendor")
    os.makedirs(d, exist_ok=True)
    return d


def _download(urls: list[str], dest: str) -> None:
    last = None
    for url in urls:
        try:
            print("下载", url)
            urllib.request.urlretrieve(url, dest)
            return
        except Exception as exc:  # 换下一个源
            last = exc
    raise RuntimeError(f"下载失败: {dest}: {last}")


def vendor_pyodide(dist: str) -> None:
    cache = _cache_dir()
    tgz = os.path.join(cache, "pyodide.tgz")
    if not os.path.exists(tgz):
        _download(list(PYODIDE_TGZ), tgz)
    out = os.path.join(dist, "pyodide")
    os.makedirs(out, exist_ok=True)
    with tarfile.open(tgz) as t:
        for name in PYODIDE_CORE:
            member = t.extractfile(f"package/{name}")
            with open(os.path.join(out, name), "wb") as f:
                f.write(member.read())
            print("pyodide:", name)
    for name in PYODIDE_PACKAGES:
        dest = os.path.join(out, name)
        if not os.path.exists(dest):
            _download([PKG_URL + name], dest)
        print("package:", name)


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
        # 4) Pyodide 运行时本地化
        vendor_pyodide(dist)
        total = sum(os.path.getsize(os.path.join(dp, f))
                    for dp, _, fs_ in os.walk(dist) for f in fs_)
        n_files = sum(len(fs_) for _, _, fs_ in os.walk(dist))
        print(f"完成: {dist}（{n_files} 个文件, {total / 1e6:.1f} MB）")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
