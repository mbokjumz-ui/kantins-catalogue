"""Install the pinned static ffprobe and FFmpeg next to the packaged media indexer."""
import base64
import hashlib
import io
from pathlib import Path
import shutil
import sys
import tarfile
import urllib.request
from zipfile import ZipFile

PACKAGES = {
    "linux-x64": ("5.2.0", "ffprobe",
        "D3UeqTLYPNs7pBWPLUYGehPdRVqU8eACox4OZy3pZUZatxye2YKlvBwEfaLdL1v2Z4FOAlLUhms0kY8m8kqSRA=="),
    "win32-x64": ("5.1.0", "ffprobe.exe",
        "jMGYeAgkrdn4e2vvYt/qakgHRE3CPju4bn5TmdPfoAm1BlX1mY9cyMd8gf5vSzI8gH8Zq5WQAyAkmekX/8TSTg=="),
}


def install(platform, destination, cache):
    version, name, digest = PACKAGES[platform]
    archive = cache / f"{platform}-{version}.tgz"
    url = f"https://registry.npmjs.org/@ffprobe-installer/{platform}/-/{archive.name}"
    if archive.exists():
        data = archive.read_bytes()
    else:
        with urllib.request.urlopen(url, timeout=90) as response:
            data = response.read()
    if hashlib.sha512(data).digest() != base64.b64decode(digest):
        raise ValueError(f"Invalid ffprobe archive: {archive}")
    if not archive.exists():
        archive.write_bytes(data)
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as package:
        with (destination / name).open("wb") as output:
            shutil.copyfileobj(package.extractfile("package/" + name), output)
        (destination / name).chmod(0o755)
        notice = package.extractfile("package/README.md").read()
        (destination / "ffprobe-README.md").write_bytes(notice + f"\n\nBinary: {url}\nSource: https://ffmpeg.org/download.html\n".encode())
    shutil.copy(Path(__file__).with_name("ffprobe-GPLv3.txt"), destination)


FFMPEG = {
    "linux-x64": (
        "5d/14/3b70aad546d18016d41ab45f41046ea0ab857a9b353fdf12f3f07a7a6f15",
        "manylinux_2_28_x86_64", "ffmpeg",
        "4749aa8d7c46c0c194373e97d0dba0b8cee66cd1c4fcea84a91ac37d46f79dc1",
    ),
    "win32-x64": (
        "d9/07/73b19acba7237928a8199c5526d9370b842bf51db457c4cbe835d7d2b9cd",
        "win_amd64", "ffmpeg.exe",
        "c5d528e1daa9c17c71d7a600c31e1a0983ca739a20dd014159b2b7431b0b1ea7",
    ),
}


def install_ffmpeg(platform, destination, cache):
    location, tag, name, digest = FFMPEG[platform]
    wheel = cache / f"imageio_ffmpeg-0.8.2-py3-none-{tag}.whl"
    url = f"https://files.pythonhosted.org/packages/{location}/{wheel.name}"
    if wheel.exists():
        data = wheel.read_bytes()
    else:
        with urllib.request.urlopen(url, timeout=120) as response:
            data = response.read()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(f"Invalid FFmpeg archive: {wheel}")
    if not wheel.exists():
        wheel.write_bytes(data)
    with ZipFile(io.BytesIO(data)) as package:
        binary, = [entry for entry in package.namelist() if entry.startswith("imageio_ffmpeg/binaries/ffmpeg-")]
        with package.open(binary) as source, (destination / name).open("wb") as output:
            shutil.copyfileobj(source, output)
        (destination / name).chmod(0o755)
        notice = package.read("imageio_ffmpeg-0.8.2.dist-info/licenses/LICENSE")
        (destination / "FFmpeg-README.txt").write_bytes(
            f"FFmpeg {binary}\n{url}\nhttps://ffmpeg.org/download.html\nSee ffprobe-GPLv3.txt\n\n".encode() + notice
        )


if __name__ == "__main__":
    install(sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3]))
    install_ffmpeg(sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3]))
