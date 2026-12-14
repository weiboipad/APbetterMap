"""构建 macOS APbetterMap.app（可选打包 .dmg）。

用法：
    .venv/bin/python tools/build_macos.py          # 构建 dist/APbetterMap.app
    .venv/bin/python tools/build_macos.py --dmg    # 同时生成 dist/APbetterMap-v<ver>-macos-<arch>.dmg
"""
import argparse
import os
from pathlib import Path
import platform
import plistlib
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from bsm.fork_version import APP_VERSION as VERSION  # noqa: E402

BUNDLE_ID = "com.apbettermap.app"
APP_NAME = "APbetterMap"
DISPLAY_NAME = "蓝原更好的地图"
DEFAULT_SIGN_IDENTITY = "APbetterMap Local Dev"


def resolve_sign_identity(explicit: str | None = None) -> str:
    """优先使用显式参数或环境变量，否则自动选用本地代码签名证书（避免重打包掉录屏权限），找不到再回退 ad-hoc。"""
    candidate = (explicit or os.environ.get("APBETTERMAP_SIGN_IDENTITY") or "").strip()
    if candidate:
        return candidate
    try:
        out = subprocess.run(
            ["security", "find-identity", "-v", "-p", "codesigning"],
            capture_output=True, text=True, check=False, timeout=5,
        ).stdout
        if f'"{DEFAULT_SIGN_IDENTITY}"' in out:
            return DEFAULT_SIGN_IDENTITY
    except OSError:
        pass
    return "-"


def make_icns(source_png: Path, target_icns: Path) -> Path:
    """使用 Pillow 将 app.png 转换为多分辨率 .icns 图标。"""
    from PIL import Image
    target_icns.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(source_png) as image:
        rgba = image.convert("RGBA")
        rgba.save(
            target_icns,
            format="ICNS",
            sizes=[(16, 16), (32, 32), (64, 64), (128, 128), (256, 256), (512, 512)],
        )
    return target_icns


def patch_info_plist(app_bundle: Path) -> None:
    plist_path = app_bundle / "Contents" / "Info.plist"
    with open(plist_path, "rb") as stream:
        plist = plistlib.load(stream)
    plist.update({
        "CFBundleName": APP_NAME,
        "CFBundleDisplayName": DISPLAY_NAME,
        "CFBundleIdentifier": BUNDLE_ID,
        "CFBundleShortVersionString": VERSION,
        "CFBundleVersion": VERSION,
        "NSHighResolutionCapable": True,
        "NSSupportsAutomaticGraphicsSwitching": True,
        "NSScreenCaptureUsageDescription": "用于只读截取游戏左上角小地图与界面文字，以实现实时定位、自动标记和奇波识别。",
        "NSLocalNetworkUsageDescription": "用于在局域网内同步实时地图位置与点位进度到手机浏览器。",
        "NSAppleEventsUsageDescription": "用于在启动失败时弹出系统错误提示框。",
    })
    with open(plist_path, "wb") as stream:
        plistlib.dump(plist, stream)


def build_app(*, clean: bool = True, create_dmg: bool = False, sign_identity: str | None = None) -> Path:
    if sys.platform != "darwin":
        raise SystemExit("tools/build_macos.py 只能在 macOS 上运行")
    build_dir = ROOT / "build"
    dist_dir = ROOT / "dist"
    icns_path = build_dir / "APbetterMap.icns"
    make_icns(ROOT / "assets" / "app.png", icns_path)
    identity = resolve_sign_identity(sign_identity)

    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm",
        "--windowed",
        "--onedir",
        "--name", APP_NAME,
        "--icon", str(icns_path),
        "--osx-bundle-identifier", BUNDLE_ID,
        "--distpath", str(dist_dir),
        "--workpath", str(build_dir / "pyinstaller"),
        "--specpath", str(build_dir),
        "--add-data", f"{ROOT / 'assets'}:assets",
        "--add-data", f"{ROOT / 'bsm' / 'web'}:bsm/web",
        "--hidden-import", "objc",
        "--hidden-import", "AppKit",
        "--hidden-import", "Foundation",
        "--hidden-import", "Quartz",
        "--hidden-import", "Vision",
        "--hidden-import", "CoreFoundation",
        "--hidden-import", "certifi",
        "--collect-data", "certifi",
        "--exclude-module", "winrt",
        "--exclude-module", "winsdk",
        "--exclude-module", "pytest",
    ]
    if clean:
        cmd.append("--clean")
    cmd.append(str(ROOT / "app.py"))

    print("运行 PyInstaller 构建 macOS .app ...")
    env = {**os.environ, "PYINSTALLER_CONFIG_DIR": str(build_dir / "pyinstaller_cache")}
    subprocess.run(cmd, cwd=ROOT, env=env, check=True)

    app_bundle = dist_dir / f"{APP_NAME}.app"
    if not app_bundle.exists():
        raise RuntimeError(f"构建失败，未找到 {app_bundle}")

    patch_info_plist(app_bundle)

    # 清理 onedir 旁路文件夹（保留 .app 即可）
    onedir_dir = dist_dir / APP_NAME
    if onedir_dir.exists() and onedir_dir.is_dir():
        shutil.rmtree(onedir_dir)

    if identity == "-":
        print("执行本地 ad-hoc 签名（提示：在钥匙串创建名为 'APbetterMap Local Dev' 的代码签名证书可避免重打包掉录屏权限）...")
        sign_cmd = ["codesign", "--force", "--deep", "--sign", "-", str(app_bundle)]
    else:
        print(f"使用固定证书签名：{identity} ...")
        sign_cmd = ["codesign", "--force", "--deep", "--sign", identity, str(app_bundle)]
    subprocess.run(sign_cmd, check=True)
    print(f"构建完成：{app_bundle}")

    if create_dmg:
        arch = platform.machine()
        dmg_path = dist_dir / f"{APP_NAME}-v{VERSION}-macos-{arch}.dmg"
        if dmg_path.exists():
            dmg_path.unlink()
        with tempfile.TemporaryDirectory() as stage_tmp:
            stage = Path(stage_tmp) / APP_NAME
            stage.mkdir()
            shutil.copytree(app_bundle, stage / app_bundle.name, symlinks=True)
            (stage / "Applications").symlink_to("/Applications")
            cmd_dmg = [
                "hdiutil", "create",
                "-volname", DISPLAY_NAME,
                "-srcfolder", str(stage),
                "-ov", "-format", "UDZO",
                str(dmg_path),
            ]
            for attempt in range(1, 4):
                try:
                    subprocess.run(cmd_dmg, check=True)
                    break
                except subprocess.CalledProcessError:
                    if attempt == 3:
                        raise
                    print(f"hdiutil 第 {attempt} 次打包失败（常见于 macOS CI 磁盘暂忙），等待重试 ...")
                    if dmg_path.exists():
                        dmg_path.unlink()
                    time.sleep(5)
        print(f"DMG 构建完成：{dmg_path}")
    return app_bundle


def main():
    parser = argparse.ArgumentParser(description="构建 macOS APbetterMap.app")
    parser.add_argument("--no-clean", action="store_true", help="跳过 PyInstaller --clean")
    parser.add_argument("--dmg", action="store_true", help="构建完成后同时生成 .dmg 安装镜像")
    parser.add_argument("--sign", default=None, help="指定代码签名证书名称（默认自动使用 'APbetterMap Local Dev'，找不到回退 '-'）")
    args = parser.parse_args()
    build_app(clean=not args.no_clean, create_dmg=args.dmg, sign_identity=args.sign)


if __name__ == "__main__":
    main()
