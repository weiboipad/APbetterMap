"""tools/build_windows.py 单元测试（跨平台可运行，不依赖 Windows 环境）。"""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import build_windows as bw  # noqa: E402


def _make_assets_zip(path: Path, entries: dict) -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        for name, data in entries.items():
            archive.writestr(name, data)
    return path


class BuildWindowsTests(unittest.TestCase):
    def test_prepare_assets_extracts_whitelisted_maps_and_notice(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_root = Path(tmp)
            assets_zip = _make_assets_zip(
                fake_root / "assets.zip",
                {
                    "maps/tiles/xysg/0_0.png": b"png-tile",
                    "maps/tiles/fls/-1_2.png.404": b"",
                    "maps/tiles/xll/0_0.png": b"should-skip-xll",
                    "maps/poi/tc-100000.js": b"js-poi",
                    "maps/poi/icons/chest.png": b"icon",
                    "maps/native/tex_minimap_200000.webp": b"webp",
                    bw.NOTICE_NAME: "自定义免责声明".encode("utf-8"),
                    "../evil.txt": b"nope",
                },
            )
            with patch.object(bw, "ROOT", fake_root):
                notice = bw.prepare_assets(fetch=False, assets_zip=assets_zip)
                self.assertEqual(notice.read_text(encoding="utf-8"), "自定义免责声明")
                self.assertTrue((fake_root / "maps" / "tiles" / "xysg" / "0_0.png").is_file())
                self.assertTrue((fake_root / "maps" / "tiles" / "fls" / "-1_2.png.404").is_file())
                self.assertTrue((fake_root / "maps" / "poi" / "tc-100000.js").is_file())
                self.assertTrue((fake_root / "maps" / "native" / "tex_minimap_200000.webp").is_file())
                self.assertFalse((fake_root / "maps" / "tiles" / "xll").exists())
                self.assertFalse((fake_root.parent / "evil.txt").exists())
                self.assertTrue(bw._has_required_maps(fake_root / "maps"))

    def test_build_portable_zip_excludes_xll_and_includes_notice(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_root = Path(tmp)
            app_dir = fake_root / "dist" / "APbetterMap"
            (app_dir / "_internal" / "assets").mkdir(parents=True)
            (app_dir / "APbetterMap.exe").write_bytes(b"MZ")
            (app_dir / "_internal" / "assets" / "app.ico").write_bytes(b"ICO")
            (fake_root / "maps" / "tiles" / "xysg").mkdir(parents=True)
            (fake_root / "maps" / "tiles" / "xysg" / "0_0.png").write_bytes(b"tile")
            (fake_root / "maps" / "tiles" / "xll").mkdir(parents=True)
            (fake_root / "maps" / "tiles" / "xll" / "0_0.png").write_bytes(b"runtime-only")
            (fake_root / "maps" / "poi").mkdir(parents=True)
            (fake_root / "maps" / "poi" / "tc-100000.js").write_bytes(b"poi")
            (fake_root / "maps" / "native").mkdir(parents=True)
            (fake_root / "maps" / "native" / "tex_minimap_200000.webp").write_bytes(b"webp")
            notice = fake_root / "build" / bw.NOTICE_NAME
            notice.parent.mkdir(parents=True)
            notice.write_text("notice", encoding="utf-8")

            with patch.object(bw, "ROOT", fake_root):
                zip_path = bw.build_portable_zip(app_dir, notice, include_assets=True)
                self.assertTrue(zip_path.is_file())
                with zipfile.ZipFile(zip_path) as archive:
                    names = set(archive.namelist())
                self.assertIn("APbetterMap/APbetterMap.exe", names)
                self.assertIn("APbetterMap/_internal/assets/app.ico", names)
                self.assertIn("APbetterMap/maps/tiles/xysg/0_0.png", names)
                self.assertIn("APbetterMap/maps/poi/tc-100000.js", names)
                self.assertIn("APbetterMap/maps/native/tex_minimap_200000.webp", names)
                self.assertIn(f"APbetterMap/{bw.NOTICE_NAME}", names)
                self.assertNotIn("APbetterMap/maps/tiles/xll/0_0.png", names)

    def test_build_installer_invokes_iscc_with_expected_defines(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_root = Path(tmp)
            app_dir = fake_root / "dist" / "APbetterMap"
            app_dir.mkdir(parents=True)
            (fake_root / "maps" / "tiles" / "xysg").mkdir(parents=True)
            (fake_root / "maps" / "tiles" / "xysg" / "0_0.png").write_bytes(b"tile")
            (fake_root / "maps" / "poi").mkdir(parents=True)
            (fake_root / "maps" / "poi" / "tc-100000.js").write_bytes(b"poi")
            (fake_root / "maps" / "native").mkdir(parents=True)
            (fake_root / "maps" / "native" / "tex_minimap_200000.webp").write_bytes(b"webp")
            (fake_root / "installer").mkdir(parents=True)
            (fake_root / "installer" / "APbetterMap.iss").write_text("; dummy", encoding="utf-8")
            notice = fake_root / "build" / bw.NOTICE_NAME
            notice.parent.mkdir(parents=True)
            notice.write_text("notice", encoding="utf-8")

            iscc_dir = fake_root / "InnoSetup7"
            (iscc_dir / "Languages").mkdir(parents=True)
            iscc_exe = iscc_dir / "ISCC.exe"
            iscc_exe.write_bytes(b"MZ")
            (iscc_dir / "Languages" / "ChineseSimplified.isl").write_text("", encoding="utf-8")

            captured = {}

            def fake_run(cmd, cwd, check):
                captured["cmd"] = cmd
                captured["cwd"] = cwd
                captured["check"] = check
                out_exe = fake_root / "dist" / f"APbetterMap-v{bw.VERSION}-win64-setup.exe"
                out_exe.write_bytes(b"SETUP")

            with patch.object(bw, "ROOT", fake_root), patch.object(bw.subprocess, "run", side_effect=fake_run):
                setup_exe = bw.build_installer(app_dir, notice, iscc_path=str(iscc_exe))
                self.assertTrue(setup_exe.is_file())
                self.assertEqual(captured["cmd"][0], str(iscc_exe))
                self.assertIn(f"/DAppVersion={bw.VERSION}", captured["cmd"])
                self.assertIn(f"/DDistDir={app_dir}", captured["cmd"])
                self.assertIn(f"/DRepoDir={fake_root}", captured["cmd"])
                self.assertIn(f"/DNoticeFile={notice}", captured["cmd"])
                self.assertIn(f"/O{fake_root / 'dist'}", captured["cmd"])


class ForkVersionAndUpdateTests(unittest.TestCase):
    def test_four_part_version_parsing_and_comparison(self):
        from bsm import fork_version, update

        self.assertEqual(fork_version.APP_VERSION, f"{fork_version.UPSTREAM_VERSION}.{fork_version.FORK_REV}")
        self.assertEqual(update.REPO, "weiboipad/APbetterMap")
        self.assertEqual(update.UPSTREAM_REPO, "KaCarl19/APbetterMap")
        self.assertFalse(update.MIRROR_ENABLED)

        self.assertEqual(update.parse_version("v1.8.1"), (1, 8, 1, 0))
        self.assertEqual(update.parse_version("v1.8.1.2"), (1, 8, 1, 2))
        self.assertEqual(update.parse_version("v2.0"), (2, 0, 0, 0))
        self.assertIsNone(update.parse_version("nightly"))

        self.assertTrue(update.is_newer("v1.8.1.1", "1.8.1"))
        self.assertTrue(update.is_newer("v1.8.1.2", "1.8.1.1"))
        self.assertTrue(update.is_newer("v1.8.2", "1.8.1.9"))
        self.assertTrue(update.is_newer("v1.8.2.1", "1.8.2"))
        self.assertFalse(update.is_newer("v1.8.1.1", "1.8.1.1"))
        self.assertFalse(update.is_newer("v1.8.1", "1.8.1.1"))
        self.assertFalse(update.is_newer("v1.8.1.0", "1.8.1"))


if __name__ == "__main__":
    unittest.main()
