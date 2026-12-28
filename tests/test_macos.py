"""macOS 平台原生能力集成测试（Quartz 窗口、Carbon 快捷键、NSWindow 悬浮窗、Apple Vision OCR、字体与路径）。"""
import subprocess
import sys
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np
from PIL import Image, ImageDraw


@unittest.skipUnless(sys.platform == "darwin", "仅在 macOS 上运行")
class MacOSPlatformTests(unittest.TestCase):
    def test_quartz_window_apis_and_screens(self):
        from bsm import capture
        screens = capture._mac_screens()
        self.assertGreaterEqual(len(screens), 1)
        idx, full, work = screens[0]
        self.assertEqual(idx, 0)
        self.assertGreater(full[2], 0)
        self.assertGreater(full[3], 0)
        self.assertGreater(work[2], 0)
        self.assertGreater(work[3], 0)

        windows = capture.list_windows()
        self.assertIsInstance(windows, list)
        likely, other = capture.game_window_choices()
        self.assertIsInstance(likely, list)
        self.assertIsInstance(other, list)
        self.assertIsNone(capture.window_client(None))
        self.assertFalse(capture.is_window(0))

    def test_carbon_global_hotkey_lifecycle(self):
        from bsm.hotkey import GlobalHotkey
        hk1 = GlobalHotkey(binding_id=101)
        hk2 = GlobalHotkey(binding_id=102)
        try:
            self.assertTrue(hk1.start("Ctrl+Alt+F11"))
            # 同一组合不能被另一个热键重复注册
            self.assertFalse(hk2.start("Ctrl+Alt+F11"))
            # 不同组合可以同时注册
            self.assertTrue(hk2.start("Ctrl+Alt+F12"))
            # 替换已有热键
            self.assertTrue(hk1.start("Ctrl+Shift+F11"))
            # 释放后原来的组合可再次注册
            self.assertTrue(hk2.start("Ctrl+Alt+F11"))
        finally:
            hk1.stop()
            hk2.stop()

    def test_macos_overlay_nswindow(self):
        import AppKit
        from bsm.overlay import OverlayWindow
        from bsm.store import overlay_defaults

        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        overlay = OverlayWindow(root, overlay_defaults(), lambda: None)
        overlay.create()
        self.assertIsNotNone(overlay.hwnd)
        self.assertIsNotNone(overlay._nswindow)
        self.assertTrue(overlay._nswindow.ignoresMouseEvents())
        self.assertEqual(overlay._nswindow.level(), AppKit.NSFloatingWindowLevel)

        # 切换到编辑模式后应允许鼠标交互
        overlay.set_editing(True, 1.0)
        self.assertFalse(overlay._nswindow.ignoresMouseEvents())
        overlay.set_editing(False, 2.0)
        self.assertTrue(overlay._nswindow.ignoresMouseEvents())
        overlay.hide()
        if overlay.window is not None:
            overlay.window.destroy()

    def test_macos_overlay_show_hide_no_tkinter_gil_crash(self):
        """回归测试：Tk 回调中有待处理的 <Configure> 布局时，显示/隐藏/改共享属性不得触发 PyEval_RestoreThread 崩溃。"""
        script = """
import tkinter as tk
from unittest.mock import patch
from bsm import capture
from bsm.overlay import OverlayWindow
from bsm.store import overlay_defaults

root = tk.Tk()
root.geometry("300x300+100+100")
lbl = tk.Label(root, text="probe")
lbl.place(x=10, y=10, width=100, height=30)
configured = []
lbl.bind("<Configure>", lambda e: configured.append(e.width))

cfg = {**overlay_defaults(), "enabled": True, "exclude_capture": True}
ov = OverlayWindow(root, cfg, lambda: None)
ov.preview = True

def step_show():
    lbl.place(x=10, y=10, width=160, height=40)
    with patch.object(capture, "window_client", return_value=(100, 100, 800, 600)), \\
         patch.object(capture, "foreground", return_value=12345):
        ov.update(1.0, (12345, (100, 100, 800, 600), None), None, None, {}, lambda *a: ([], set()), 0)
    root.after(150, step_hide)

def step_hide():
    assert ov._nswindow is not None
    assert ov._nswindow.isVisible(), "overlay should become visible"
    lbl.place(x=10, y=10, width=180, height=40)
    ov.hide()
    root.after(120, step_finish)

def step_finish():
    assert not ov._nswindow.isVisible(), "overlay should hide cleanly"
    assert 160 in configured and 180 in configured, f"unexpected configure events: {configured}"
    print("OK")
    root.quit()

root.after(100, step_show)
root.mainloop()
"""
        proc = subprocess.run(
            [sys.executable, "-c", script],
            capture_output=True, text=True, timeout=20,
        )
        self.assertEqual(
            proc.returncode, 0,
            f"子进程异常退出 rc={proc.returncode}\nstdout={proc.stdout}\nstderr={proc.stderr}",
        )
        self.assertIn("OK", proc.stdout)

    def test_macos_fonts_theme_and_geometry(self):
        from bsm.render import ui_font
        from bsm.theme import UI_FONT, apply_theme, dark_title
        from bsm.ui import geometry_on_screen

        self.assertEqual(UI_FONT, "PingFang SC")
        font_obj = ui_font(16)
        self.assertTrue(hasattr(font_obj, "path") and font_obj.path)
        self.assertTrue(geometry_on_screen("900x600+100+100"))
        self.assertFalse(geometry_on_screen("900x600+99999+99999"))

        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        apply_theme(root)
        dark_title(root.winfo_id(), True)
        dark_title(root.winfo_id(), False)

    def test_posix_instance_lock_and_frozen_root(self):
        import tempfile
        import app as app_mod
        with tempfile.TemporaryDirectory() as tmp, patch.object(app_mod, "ROOT", Path(tmp)):
            stream1, exists1 = app_mod._acquire_posix_instance_lock()
            self.assertFalse(exists1)
            self.assertIsNotNone(stream1)
            try:
                stream2, exists2 = app_mod._acquire_posix_instance_lock()
                self.assertTrue(exists2)
                self.assertIsNone(stream2)
            finally:
                stream1.close()

    def test_apple_vision_chinese_ocr(self):
        from bsm.kibo_catch import WinOcr
        from bsm.render import ui_font

        img = Image.new("RGB", (460, 120), (18, 22, 30))
        draw = ImageDraw.Draw(img)
        draw.text((24, 34), "异色奇波 退出骑乘 放生", fill=(250, 250, 250), font=ui_font(36))
        bgr = cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR)

        ocr = WinOcr()
        text = ocr.recognize(bgr)
        # 在受限沙盒下 IOSurface 分配可能失败，若非沙盒则必须正确识别中文
        if not text and ocr._recognize_failures > 0:
            self.skipTest("Vision OCR 在当前受限沙盒中无法分配 CVPixelBuffer")
        self.assertIn("异色", text)
        self.assertIn("骑乘", text)

    def test_mac_titlebar_height_detection(self):
        from bsm.capture import _mac_titlebar_height
        # 模拟带 38px 灰色标题栏的 macOS 窗口画面
        frame = np.full((600, 800, 3), 30, dtype=np.uint8)
        frame[:38, :] = 140
        self.assertEqual(_mac_titlebar_height(frame), 38)
        # 无标题栏（全屏或无边框）应返回 0
        borderless = np.full((600, 800, 3), 80, dtype=np.uint8)
        self.assertEqual(_mac_titlebar_height(borderless), 0)

    def test_dock_reopen_restores_minimized_window(self):
        from bsm.ui import MapWindow
        root = tk.Tk()
        root.title("蓝原更好的地图 · APbetterMap")
        self.addCleanup(root.destroy)
        win = MapWindow.__new__(MapWindow)
        win.root = root
        root.createcommand("::tk::mac::ReopenApplication", win.restore_from_dock)
        root.iconify()
        root.update()
        self.assertEqual(root.state(), "iconic")
        root.tk.call("::tk::mac::ReopenApplication")
        root.update()
        self.assertEqual(root.state(), "normal")

    def test_macos_show_schedules_update_card_startup(self):
        from unittest.mock import Mock
        from bsm.ui import MapWindow
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        win = MapWindow.__new__(MapWindow)
        win.root = root
        win.update_card = Mock()
        win.update_timer = None
        win.startup_guard_timer = None
        with patch("bsm.ui.foreground", return_value=None), patch("bsm.ui.dark_title"):
            win.show()
        self.assertIsNotNone(win.update_timer)
        root.after_cancel(win.update_timer)


if __name__ == "__main__":
    unittest.main()
