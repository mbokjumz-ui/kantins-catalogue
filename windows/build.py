"""Build a portable Windows x64 ZIP from pinned upstream binaries."""
import argparse
import hashlib
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from zipfile import ZIP_DEFLATED, ZipFile

PROJECT = Path(__file__).resolve().parent
APP = "Kantins-Catalogue"
RELEASE = f"{APP}-1.0-Windows-x64"
OFFICE_WHEELS = {
    "pillow-10.4.0-cp38-cp38-win_amd64.whl": (
        "f2/75/3cb820b2812405fc7feb3d0deb701ef0c3de93dc02597115e00704591bc9",
        "5161eef006d335e46895297f642341111945e2c1c899eb406882a6c61a4357ab",
    ),
    "olefile-0.47-py2.py3-none-any.whl": (
        "17/d3/b64c356a907242d719fc668b71befd73324e47ab46c8ebbbede252c154b2",
        "543c7da2a7adadf21214938bb79c83ea12b473a4b6ee4ad4bf854e7715e13d1f",
    ),
    "xlrd-2.0.2-py2.py3-none-any.whl": (
        "1a/62/c8d562e7766786ba6587d09c5a8ba9f718ed3fa8af7f4553e8f91c36f302",
        "ea762c3d29f4cca48d82df517b6d89fbce4db3107f9d78713e48cd321d5c9aa9",
    ),
}
DEPENDENCIES = {
    **{name: (f"https://files.pythonhosted.org/packages/{location}/{name}", digest)
       for name, (location, digest) in OFFICE_WHEELS.items()},
    "pdfium.whl": (
        "https://files.pythonhosted.org/packages/27/50/73023b28115d518e2e6a5b8f55e597bc6f64302bedc0fb80abb90fbe2e1c/"
        "pypdfium2-5.16.1-py3-none-win_amd64.whl",
        "90e3484ee3eec10daddf2d1509e7d7bd06e845437b76941e870720633df13391",
    ),
    "python-3.8.10-embed-amd64.zip": (
        "https://www.python.org/ftp/python/3.8.10/python-3.8.10-embed-amd64.zip",
        "abbe314e9b41603dde0a823b76f5bbbe17b3de3e5ac4ef06b759da5466711271",
    ),
    "PySide2.whl": (
        "https://files.pythonhosted.org/packages/ed/5e/d0d540385dcc5eeda877a4288a9a4970e0e7b2282e840c2b08ce5442542e/"
        "PySide2-5.15.2.1-5.15.2-cp35.cp36.cp37.cp38.cp39.cp310-none-win_amd64.whl",
        "af6b263fe63ba6dea7eaebae80aa7b291491fe66f4f0057c0aafe780cc83da9d",
    ),
    "shiboken2.whl": (
        "https://files.pythonhosted.org/packages/26/bd/a1b31f49eb35888eae318c27327732b1036f0d921e5c8ec2e7a4276e7445/"
        "shiboken2-5.15.2.1-5.15.2-cp35.cp36.cp37.cp38.cp39.cp310-none-win_amd64.whl",
        "a0d0fdeb12b72c8af349b9642ccc67afd783dca449309f45e78cda50272fd6b7",
    ),
}
QT_FILES = {
    "__init__.py", "_config.py", "_git_pyside_version.py", "pyside2.abi3.dll",
    "QtCore.pyd", "QtGui.pyd", "QtWidgets.pyd", "Qt5Core.dll", "Qt5Gui.dll", "Qt5Widgets.dll",
    "Qt5Qml.dll", "Qt5Network.dll", "Qt5Svg.dll",
    "d3dcompiler_47.dll", "libEGL.dll", "libGLESv2.dll", "opengl32sw.dll",
    "plugins/platforms/qwindows.dll", "plugins/platforms/qoffscreen.dll",
    "plugins/imageformats/qgif.dll", "plugins/imageformats/qicns.dll",
    "plugins/imageformats/qico.dll", "plugins/imageformats/qjpeg.dll",
    "plugins/imageformats/qsvg.dll", "plugins/imageformats/qtiff.dll", "plugins/imageformats/qwebp.dll",
}
SHIBOKEN_FILES = {
    "__init__.py", "_config.py", "_git_shiboken_module_version.py", "shiboken2.abi3.dll",
    "shiboken2.pyd",
}
VC_FILES = {"msvcp140.dll", "msvcp140_1.dll", "msvcp140_2.dll", "msvcp140_codecvt_ids.dll"}


def download(directory, name):
    url, checksum = DEPENDENCIES[name]
    path = directory / name
    if not path.exists():
        with tempfile.NamedTemporaryFile(dir=directory, delete=False) as temporary:
            temporary_path = Path(temporary.name)
        try:
            with urllib.request.urlopen(url, timeout=60) as response, temporary_path.open("wb") as output:
                shutil.copyfileobj(response, output)
            verify(temporary_path, checksum)
            temporary_path.replace(path)
        finally:
            temporary_path.unlink(missing_ok=True)
    else:
        verify(path, checksum)
    return path


def verify(path, checksum):
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    if digest.hexdigest() != checksum:
        raise ValueError(f"SHA-256 tidak sesuai: {path}")


def compile_launcher(build, launcher):
    if launcher:
        shutil.copyfile(launcher, build / f"{APP}.exe")
        return
    compiler = shutil.which("x86_64-w64-mingw32-gcc")
    if compiler:
        subprocess.run([compiler, "-municode", "-mwindows", "-Os", "-s", "-Wall", "-Wextra",
                        str(PROJECT / "launcher.c"), "-o", str(build / f"{APP}.exe")], check=True)
        return
    if not shutil.which("podman"):
        raise SystemExit("Siapkan x86_64-w64-mingw32-gcc atau Podman untuk launcher.")
    subprocess.run([
        "podman", "run", "--rm", "--security-opt", "label=disable",
        "--volume", f"{PROJECT / 'launcher.c'}:/src/launcher.c:ro",
        "--volume", f"{build}:/output", "docker.io/library/ubuntu:24.04", "bash", "-ec",
        "apt-get update -qq && apt-get install -y -qq --no-install-recommends gcc-mingw-w64-x86-64 "
        f"&& x86_64-w64-mingw32-gcc -municode -mwindows -Os -s -Wall -Wextra /src/launcher.c -o /output/{APP}.exe",
    ], check=True)


def install_wheel(path, runtime, package, modules):
    with ZipFile(path) as archive:
        archive.extractall(runtime, [f"{package}/{name}" for name in modules])
        for entry in archive.namelist():
            if ".dist-info/LICENSE." in entry:
                archive.extract(entry, runtime)
        if package == "PySide2":
            for name in VC_FILES:
                (runtime / name).write_bytes(archive.read(f"{package}/{name}"))


def package(directory, cache, launcher):
    runtime = directory / "runtime"
    with ZipFile(download(cache, "python-3.8.10-embed-amd64.zip")) as archive:
        archive.extractall(runtime)
    (runtime / "python38._pth").write_text("python38.zip\n.\n../app\n", encoding="ascii")
    for name in OFFICE_WHEELS:
        with ZipFile(download(cache, name)) as wheel:
            wheel.extractall(runtime)
    with ZipFile(download(cache, "pdfium.whl")) as pdfium:
        pdfium.extractall(runtime)
    install_wheel(download(cache, "PySide2.whl"), runtime, "PySide2", QT_FILES)
    install_wheel(download(cache, "shiboken2.whl"), runtime, "shiboken2", SHIBOKEN_FILES)
    shutil.copytree(PROJECT / "src", directory / "app", ignore=shutil.ignore_patterns("__pycache__"))
    for name in ("README.md", "update.cmd"):
        shutil.copyfile(PROJECT / name, directory / name)
    subprocess.run([sys.executable, str(PROJECT.parent / "packaging" / "bundle_probe.py"),
                    "win32-x64", str(directory / "app"), str(cache)], check=True)
    compile_launcher(directory, launcher)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=PROJECT / "dist" / "cache")
    parser.add_argument("--output", type=Path, default=PROJECT / "dist")
    parser.add_argument("--launcher", type=Path, help="Use a launcher built from launcher.c.")
    args = parser.parse_args()
    args.cache.mkdir(parents=True, exist_ok=True)
    args.output.mkdir(parents=True, exist_ok=True)
    output = args.output / f"{RELEASE}.zip"
    with tempfile.TemporaryDirectory(dir=args.output) as staging:
        directory = Path(staging).resolve() / RELEASE
        directory.mkdir()
        package(directory, args.cache, args.launcher)
        archive = Path(staging) / output.name
        with ZipFile(archive, "w", compression=ZIP_DEFLATED, compresslevel=6) as zipped:
            for path in sorted(directory.rglob("*")):
                if path.is_file():
                    zipped.write(path, path.relative_to(directory.parent))
        archive.replace(output)
    print(output.resolve())


if __name__ == "__main__":
    main()
