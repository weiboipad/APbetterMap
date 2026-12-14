"""构建 Windows APbetterMap（PyInstaller onedir、便携版 full.zip、Inno Setup 安装包 setup.exe）。

用法：
    python tools/build_windows.py --all                    # 拉取素材并构建 exe + full.zip + setup.exe
    python tools/build_windows.py                          # 仅构建 dist/APbetterMap/APbetterMap.exe
    python tools/build_windows.py --fetch-assets --zip     # 拉取素材并生成 dist/APbetterMap-v<ver>-win64-full.zip
    python tools/build_windows.py --fetch-assets --installer  # 拉取素材并生成 dist/APbetterMap-v<ver>-win64-setup.exe
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from urllib.request import Request, urlopen
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

from bsm.fork_version import APP_VERSION as VERSION  # noqa: E402
from bsm.update import UPSTREAM_REPO, USER_AGENT, assets_bundle, latest_release  # noqa: E402

APP_NAME = "APbetterMap"
NOTICE_NAME = "素材来源与免责声明.txt"
DEFAULT_NOTICE_TEXT = """蓝原更好的地图 APbetterMap — 素材来源与免责声明

本项目是玩家个人制作的非官方工具，与《蓝色星原：旅谣》的开发商、发行商及第三方素材站点均无任何关联，也未获得其授权或认可。

附带地图素材来源：
- 新芽山谷、弗利斯城邦底图瓦片：B站 Wiki「蓝色星原：旅谣 WIKI」社区地图（wiki.biligame.com/ap）
- 夏露露村底图、互动地图点位数据与图标、区域轮廓与名称：星原档案室（promilia.wiki）
- 地图上的游戏图标：素素地图（lsxy.susudesu.com，CC BY-NC 4.0；游戏图片版权归上海蛮啾）

附带素材仅供个人非商业使用，请勿二次分发或用于商业用途。
完整说明请参见项目 README：https://github.com/KaCarl19/APbetterMap
"""

# 允许从上游素材包解压到 maps/ 的白名单路径（与 bsm/assets.py 一致，防止路径穿越）
_BUNDLE_MEMBER = re.compile(
    r"maps/(?:tiles/(?:xysg|fls)/-?\d{1,2}_-?\d{1,2}\.png(?:\.404)?"
    r"|poi/(?:tc-\d{6}|region-exploration-data)\.js"
    r"|poi/icons/[a-z-]{2,32}\.(?:png|svg)|poi/icons/game/[a-z0-9_]{2,40}\.png"
    r"|native/tex_minimap_\d{6}\.webp)"
)

WINRT_HIDDEN_IMPORTS = (
    "winrt",
    "winrt.system",
    "winrt.windows.foundation",
    "winrt.windows.foundation.collections",
    "winrt.windows.globalization",
    "winrt.windows.graphics.imaging",
    "winrt.windows.media.ocr",
    "winrt.windows.security.cryptography",
    "winrt.windows.storage.streams",
)


def _github_opener(request, timeout=20):
    """支持通过 GITHUB_TOKEN / GH_TOKEN 避免 GitHub Actions 上遇到 API 限流。"""
    token = (os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or "").strip()
    if isinstance(request, str):
        headers = {"User-Agent": USER_AGENT}
        if token and request.startswith("https://api.github.com/"):
            headers["Authorization"] = f"Bearer {token}"
        request = Request(request, headers=headers)
    elif token and request.full_url.startswith("https://api.github.com/"):
        request.add_header("Authorization", f"Bearer {token}")
    return urlopen(request, timeout=timeout)


def _has_required_maps(maps_dir: Path) -> bool:
    return (
        any((maps_dir / "tiles").rglob("*.png"))
        and any((maps_dir / "poi").glob("*.js"))
        and any((maps_dir / "native").glob("*.webp"))
    )


def prepare_assets(
    *,
    fetch: bool = False,
    assets_zip: Path | None = None,
    notice_out: Path | None = None,
) -> Path:
    """确保 maps/ 素材就绪并返回 素材来源与免责声明.txt 路径。"""
    maps_dir = ROOT / "maps"
    build_dir = ROOT / "build"
    build_dir.mkdir(parents=True, exist_ok=True)
    # 临时文件用纯 ASCII 名称，避免英文 Windows 下 ISCC 命令行参数受系统代码页影响；
    # 安装包通过 APbetterMap.iss 的 DestName、便携包通过 arcname 还原为「素材来源与免责声明.txt」。
    notice_path = notice_out or (build_dir / "NOTICE.txt")

    zip_path = assets_zip
    if zip_path is None and fetch:
        release = latest_release(timeout=20, opener=_github_opener, repo=UPSTREAM_REPO)
        bundle = assets_bundle(release)
        if bundle is None:
            raise RuntimeError(f"上游最新 Release ({release.get('tag')}) 中未找到 APbetterMap-assets-*.zip")
        zip_path = build_dir / bundle["name"]
        if not zip_path.is_file() or (bundle["size"] and zip_path.stat().st_size != bundle["size"]):
            print(f"正在下载上游地图素材包：{bundle['name']} ({bundle['size'] / 1e6:.1f} MB) ...")
            part = zip_path.with_suffix(".zip.part")
            try:
                with _github_opener(bundle["url"], timeout=60) as reply, open(part, "wb") as output:
                    shutil.copyfileobj(reply, output, length=1 << 20)
                part.replace(zip_path)
            finally:
                part.unlink(missing_ok=True)
        else:
            print(f"复用已下载的素材包：{zip_path}")

    if zip_path is not None:
        if not zip_path.is_file():
            raise FileNotFoundError(f"未找到指定的素材包：{zip_path}")
        extracted = 0
        with zipfile.ZipFile(zip_path, "r") as archive:
            for member in archive.infolist():
                if member.is_dir():
                    continue
                name = member.filename.replace("\\", "/")
                if name == NOTICE_NAME:
                    notice_path.write_bytes(archive.read(member))
                    continue
                if not _BUNDLE_MEMBER.fullmatch(name):
                    continue
                target = ROOT / name
                if target.is_file() and target.stat().st_size == member.file_size:
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(archive.read(member))
                extracted += 1
        print(f"素材包解压完成：新增/更新 {extracted} 个文件到 {maps_dir}")

    if not notice_path.is_file():
        existing_root_notice = ROOT / NOTICE_NAME
        if existing_root_notice.is_file():
            shutil.copy2(existing_root_notice, notice_path)
        else:
            notice_path.write_text(DEFAULT_NOTICE_TEXT, encoding="utf-8")

    return notice_path


def find_iscc(explicit: str | None = None) -> Path:
    """查找 Inno Setup 编译器 ISCC.exe。"""
    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit))
    env_iscc = (os.environ.get("ISCC_PATH") or "").strip()
    if env_iscc:
        candidates.append(Path(env_iscc))
    which_iscc = shutil.which("ISCC") or shutil.which("ISCC.exe")
    if which_iscc:
        candidates.append(Path(which_iscc))

    local_app_data = os.environ.get("LOCALAPPDATA", "")
    program_files = os.environ.get("ProgramFiles", r"C:\Program Files")
    program_files_x86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
    for base in (local_app_data + r"\Programs", program_files, program_files_x86):
        if not base.strip("\\"):
            continue
        for ver in ("Inno Setup 7", "Inno Setup 6"):
            candidates.append(Path(base) / ver / "ISCC.exe")

    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise FileNotFoundError(
        "未找到 Inno Setup 编译器 ISCC.exe；请安装 Inno Setup 7（或 6.5+）并通过 --iscc 或 PATH 指定。"
    )


def build_onedir(*, clean: bool = True) -> Path:
    if sys.platform != "win32":
        raise SystemExit("tools/build_windows.py 的 PyInstaller 构建只能在 Windows 上运行")
    build_dir = ROOT / "build"
    dist_dir = ROOT / "dist"
    icon_path = ROOT / "assets" / "app.ico"

    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm",
        "--windowed",
        "--onedir",
        "--name", APP_NAME,
        "--icon", str(icon_path),
        "--distpath", str(dist_dir),
        "--workpath", str(build_dir / "pyinstaller"),
        "--specpath", str(build_dir),
        "--add-data", f"{ROOT / 'assets'};assets",
        "--add-data", f"{ROOT / 'bsm' / 'web'};bsm/web",
        "--collect-all", "winrt",
        "--exclude-module", "objc",
        "--exclude-module", "AppKit",
        "--exclude-module", "Foundation",
        "--exclude-module", "Quartz",
        "--exclude-module", "Vision",
        "--exclude-module", "CoreFoundation",
        "--exclude-module", "pytest",
    ]
    for mod in WINRT_HIDDEN_IMPORTS:
        cmd.extend(["--hidden-import", mod])
    if clean:
        cmd.append("--clean")
    cmd.append(str(ROOT / "app.py"))

    print("运行 PyInstaller 构建 Windows onedir ...")
    env = {**os.environ, "PYINSTALLER_CONFIG_DIR": str(build_dir / "pyinstaller_cache")}
    subprocess.run(cmd, cwd=ROOT, env=env, check=True)

    app_dir = dist_dir / APP_NAME
    exe_path = app_dir / f"{APP_NAME}.exe"
    if not exe_path.is_file():
        raise RuntimeError(f"构建失败，未找到 {exe_path}")
    print(f"Windows onedir 构建完成：{app_dir}")
    return app_dir


def _iter_bundled_map_files(maps_dir: Path):
    for sub in ("tiles", "poi", "native"):
        sub_dir = maps_dir / sub
        if not sub_dir.is_dir():
            continue
        for file_path in sorted(sub_dir.rglob("*")):
            if not file_path.is_file():
                continue
            rel = file_path.relative_to(maps_dir)
            # 与 installer/APbetterMap.iss 一致：排除运行时生成的 tiles/xll
            if rel.parts[:2] == ("tiles", "xll"):
                continue
            yield file_path, Path("maps") / rel


def build_portable_zip(
    app_dir: Path,
    notice_path: Path,
    *,
    include_assets: bool = True,
) -> Path:
    dist_dir = ROOT / "dist"
    suffix = "win64-full" if include_assets else "win64-lite"
    zip_path = dist_dir / f"{APP_NAME}-v{VERSION}-{suffix}.zip"
    if zip_path.exists():
        zip_path.unlink()

    maps_dir = ROOT / "maps"
    if include_assets and not _has_required_maps(maps_dir):
        raise RuntimeError(
            f"构建便携完整包需要地图素材，但 {maps_dir} 缺少 tiles/poi/native；请加上 --fetch-assets 或 --no-assets。"
        )

    print(f"正在打包便携版 ZIP：{zip_path} ...")
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for file_path in sorted(app_dir.rglob("*")):
            if file_path.is_file():
                arcname = Path(APP_NAME) / file_path.relative_to(app_dir)
                archive.write(file_path, arcname.as_posix())
        if include_assets:
            for file_path, rel_arc in _iter_bundled_map_files(maps_dir):
                archive.write(file_path, (Path(APP_NAME) / rel_arc).as_posix())
        archive.write(notice_path, (Path(APP_NAME) / NOTICE_NAME).as_posix())

    print(f"便携版 ZIP 构建完成：{zip_path} ({zip_path.stat().st_size / 1e6:.1f} MB)")
    return zip_path


def build_installer(
    app_dir: Path,
    notice_path: Path,
    *,
    iscc_path: str | None = None,
) -> Path:
    maps_dir = ROOT / "maps"
    if not _has_required_maps(maps_dir):
        raise RuntimeError(
            f"构建 Inno Setup 安装包需要地图素材，但 {maps_dir} 缺少 tiles/poi/native；请加上 --fetch-assets。"
        )
    iscc = find_iscc(iscc_path)
    chs_isl = iscc.parent / "Languages" / "ChineseSimplified.isl"
    if not chs_isl.is_file():
        raise FileNotFoundError(
            f"Inno Setup 缺少简体中文语言文件：{chs_isl}；请安装 Inno Setup 7（或 6.5+）或补齐 ChineseSimplified.isl。"
        )
    iss_file = ROOT / "installer" / "APbetterMap.iss"
    dist_dir = ROOT / "dist"
    cmd = [
        str(iscc),
        f"/DAppVersion={VERSION}",
        f"/DDistDir={app_dir}",
        f"/DRepoDir={ROOT}",
        f"/DNoticeFile={notice_path}",
        f"/O{dist_dir}",
        str(iss_file),
    ]
    print(f"运行 Inno Setup 编译器 ({iscc}) 构建安装包 ...")
    subprocess.run(cmd, cwd=ROOT, check=True)
    setup_exe = dist_dir / f"{APP_NAME}-v{VERSION}-win64-setup.exe"
    if not setup_exe.is_file():
        raise RuntimeError(f"安装包构建失败，未找到 {setup_exe}")
    print(f"安装包构建完成：{setup_exe} ({setup_exe.stat().st_size / 1e6:.1f} MB)")
    return setup_exe


def main():
    parser = argparse.ArgumentParser(description="构建 Windows APbetterMap 产物")
    parser.add_argument("--no-clean", action="store_true", help="跳过 PyInstaller --clean")
    parser.add_argument("--fetch-assets", action="store_true", help="从上游 GitHub Release 自动下载并解压地图素材包")
    parser.add_argument("--assets-zip", type=Path, default=None, help="使用本地 APbetterMap-assets-*.zip 素材包")
    parser.add_argument("--no-assets", action="store_true", help="便携版 ZIP 不附带地图素材（输出 win64-lite.zip）")
    parser.add_argument("--zip", action="store_true", help="生成便携版 .zip")
    parser.add_argument("--installer", action="store_true", help="使用 Inno Setup 生成 setup.exe 安装包")
    parser.add_argument("--all", action="store_true", help="等同于 --fetch-assets --zip --installer")
    parser.add_argument("--iscc", default=None, help="显式指定 ISCC.exe 路径")
    args = parser.parse_args()

    fetch = args.fetch_assets or args.all
    make_zip = args.zip or args.all
    make_installer = args.installer or args.all
    include_assets = not args.no_assets

    if make_installer and not include_assets:
        raise SystemExit("installer/APbetterMap.iss 固定打包 maps/，不能与 --no-assets 同时使用")

    notice_path = prepare_assets(fetch=fetch, assets_zip=args.assets_zip)
    app_dir = build_onedir(clean=not args.no_clean)
    if make_zip:
        build_portable_zip(app_dir, notice_path, include_assets=include_assets)
    if make_installer:
        build_installer(app_dir, notice_path, iscc_path=args.iscc)


if __name__ == "__main__":
    main()
