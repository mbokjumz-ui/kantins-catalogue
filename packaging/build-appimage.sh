#!/usr/bin/env bash
set -euo pipefail

project=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
build_dir=$(mktemp -d)
trap 'rm -rf -- "$build_dir"' EXIT
chmod 755 "$build_dir"

base_image=docker.io/library/ubuntu@sha256:2cdbdced2e493da98397988c0b9d4da21e8d4e4294a9bda51ee17d2df95e246a
appimage=Kantins-Catalogue-1.0-x86_64.AppImage

download() {
    local url=$1 checksum=$2 destination=$3
    curl -fsSL --retry 3 --header 'Accept: application/octet-stream' --output "$destination" "$url"
    printf '%s  %s\n' "$checksum" "$destination" | sha256sum --check --status
}

download https://github.com/AppImage/appimagetool/releases/download/1.9.1/appimagetool-x86_64.AppImage \
    ed4ce84f0d9caff66f50bcca6ff6f35aae54ce8135408b3fa33abfc3cb384eb0 "$build_dir/appimagetool"
download https://api.github.com/repos/AppImage/type2-runtime/releases/assets/657374641 \
    617aa77314d57c8b8e4fae9c3f0b35af7b30d5529cb69e98f64f92510ed98a46 "$build_dir/runtime-x86_64"
chmod +x "$build_dir/appimagetool"

podman run --rm -i --platform linux/amd64 --security-opt label=disable \
    --volume "$project:/src:ro" --volume "$build_dir:/build" "$base_image" \
    bash -se <<'BUILD'
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y --no-install-recommends \
    binutils ca-certificates desktop-file-utils file fonts-dejavu-core libdbus-1-3 \
    libegl1 libfontconfig1 libgl1 libglib2.0-0t64 libgssapi-krb5-2 libgtk-3-0t64 \
    libpython3.12 libxrender1 \
    libwayland-client0 libwayland-cursor0 libwayland-egl1 libxcb-cursor0 \
    libxcb-icccm4 libxcb-image0 libxcb-keysyms1 libxcb-randr0 libxcb-render-util0 \
    libxcb-shape0 libxcb-xfixes0 libxcb-xinerama0 libxcb-xkb1 libxkbcommon-x11-0 \
    python3-venv xdg-utils
python3 -m venv /opt/build-venv
export PATH="/opt/build-venv/bin:$PATH"
python -m pip install --disable-pip-version-check 'PyInstaller==6.22.3' 'PySide6-Essentials==6.11.3' 'pypdfium2==5.16.1' 'Pillow==13.0.0' 'olefile==0.47' 'xlrd==2.0.2'

cd /build
desktop-file-validate /src/packaging/kantins-catalogue.desktop
pyinstaller --collect-all pypdfium2 --collect-all pypdfium2_raw --noconfirm --onedir --name kantins-catalogue /src/app.py

appdir=/build/AppDir
mkdir -p "$appdir/usr/bin"
mv /build/dist/kantins-catalogue "$appdir/usr/bin/"
python /src/packaging/bundle_probe.py linux-x64 "$appdir/usr/bin/kantins-catalogue/_internal" /build
cp /src/packaging/kantins-catalogue.desktop "$appdir/"
install -m 755 /src/packaging/AppRun "$appdir/AppRun"
QT_QPA_PLATFORM=offscreen PYTHONPATH=/src python - "$appdir/kantins-catalogue.png" <<'PYTHON'
import sys

from PySide6.QtWidgets import QApplication

from appearance import disc

app = QApplication([])
if not disc(128).save(sys.argv[1]):
    raise SystemExit("Could not save the AppImage icon")
PYTHON

ARCH=x86_64 /build/appimagetool --appimage-extract-and-run \
    --runtime-file /build/runtime-x86_64 "$appdir" /build/Kantins-Catalogue-1.0-x86_64.AppImage
BUILD

mkdir -p "$project/dist"
install -m 755 "$build_dir/$appimage" "$project/dist/$appimage"
printf '%s\n' "$project/dist/$appimage"
