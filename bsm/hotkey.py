"""Global hotkeys: Win32 RegisterHotKey on Windows, Carbon RegisterEventHotKey on macOS."""
import ctypes as c
from ctypes import wintypes as w
from queue import SimpleQueue
import re
import sys
from threading import Event, Lock, Thread

from . import capture

WM_QUIT, WM_HOTKEY = 0x12, 0x312
MODIFIERS = {"Ctrl": 0x0002, "Alt": 0x0001, "Shift": 0x0004}
DEFAULT_OVERLAY_KEY, DEFAULT_DONE_KEY = "Ctrl+Alt+M", "Ctrl+Alt+D"

_MAC_MODIFIERS = {"Ctrl": 0x1000, "Alt": 0x0800, "Shift": 0x0200}
_MAC_KEY_TO_VK = {
    "A": 0, "S": 1, "D": 2, "F": 3, "H": 4, "G": 5, "Z": 6, "X": 7, "C": 8, "V": 9,
    "B": 11, "Q": 12, "W": 13, "E": 14, "R": 15, "Y": 16, "T": 17,
    "1": 18, "2": 19, "3": 20, "4": 21, "6": 22, "5": 23, "9": 25, "7": 26, "8": 28, "0": 29,
    "O": 31, "U": 32, "I": 34, "P": 35, "L": 37, "J": 38, "K": 40, "N": 45, "M": 46,
    "F1": 122, "F2": 120, "F3": 99, "F4": 118, "F5": 96, "F6": 97,
    "F7": 98, "F8": 100, "F9": 101, "F10": 109, "F11": 103, "F12": 111,
}
_MAC_VK_TO_KEY = {vk: key for key, vk in _MAC_KEY_TO_VK.items()}


def parse_hotkey(value):
    """Normalize a combo for storage and display, including legacy letters."""
    if not isinstance(value, str) or not value.isascii():
        return None
    *modifiers, key = (part.strip().upper() for part in value.split("+"))
    if not modifiers and re.fullmatch("[A-Z]", key):
        modifiers = ["CTRL", "ALT"]
    if (len(set(modifiers)) != len(modifiers)
            or set(modifiers) - {"CTRL", "ALT", "SHIFT"}
            or not {"CTRL", "ALT"}.intersection(modifiers)
            or not re.fullmatch(r"[A-Z0-9]|F(?:[1-9]|1[0-2])", key)):
        return None
    return "+".join([mod for mod in MODIFIERS if mod.upper() in modifiers] + [key])


def hotkey_hint(settings):
    return f"{settings['hotkey']} 悬浮窗 · {settings['done_hotkey']} 标记完成"


def event_hotkey(keycode, state):
    """Tk on Windows supplies a virtual-key code, even for shifted digits.
    Alt is 0x20000; 0x8 is NumLock on Windows and must not count as Alt."""
    if 0x30 <= keycode <= 0x39 or 0x41 <= keycode <= 0x5A:
        key = chr(keycode)
    elif 0x70 <= keycode <= 0x7B:
        key = f"F{keycode - 0x6F}"
    else:
        return None
    mods = [name for name, mask in (("Ctrl", 0x4), ("Alt", 0x20000), ("Shift", 0x1))
            if state & mask]
    return parse_hotkey("+".join([*mods, key])) if mods else None


def tk_event_hotkey(event):
    """Parse a Tk KeyPress event across platforms."""
    if sys.platform != "darwin":
        return event_hotkey(event.keycode, event.state)
    key = None
    vk = (event.keycode >> 24) & 0xFF if event.keycode > 0xFF else event.keycode
    if vk in _MAC_VK_TO_KEY:
        key = _MAC_VK_TO_KEY[vk]
    else:
        try:
            import AppKit
            ns_event = AppKit.NSApp().currentEvent() if AppKit.NSApp() else None
            if ns_event is not None and hasattr(ns_event, "keyCode"):
                key = _MAC_VK_TO_KEY.get(int(ns_event.keyCode()))
        except Exception:  # noqa: BLE001
            pass
    if key is None:
        sym = str(getattr(event, "keysym", "") or "").upper()
        if re.fullmatch(r"[A-Z0-9]|F(?:[1-9]|1[0-2])", sym):
            key = sym
    if key is None:
        return None
    mods = []
    state = int(getattr(event, "state", 0) or 0)
    try:
        import AppKit
        flags = int(AppKit.NSEvent.modifierFlags())
        if flags & AppKit.NSEventModifierFlagControl or state & 0x4:
            mods.append("Ctrl")
        if flags & AppKit.NSEventModifierFlagOption or state & (0x10 | 0x20000):
            mods.append("Alt")
        if flags & AppKit.NSEventModifierFlagShift or state & 0x1:
            mods.append("Shift")
    except Exception:  # noqa: BLE001
        for name, mask in (("Ctrl", 0x4), ("Alt", 0x10 | 0x20000), ("Shift", 0x1)):
            if state & mask:
                mods.append(name)
    return parse_hotkey("+".join([*mods, key])) if mods else None


def _fourcc(code):
    return int.from_bytes(code.encode("ascii"), "big")


class _MacCarbonManager:
    """Process-wide Carbon RegisterEventHotKey dispatcher on macOS."""

    def __init__(self):
        self._lock = Lock()
        self._carbon = None
        self._handler_ref = None
        self._callback = None
        self._queues = {}  # binding_id -> SimpleQueue
        self._active = {}  # binding_id -> (combo, hotkey_ref)

    def _ensure_loaded(self):
        if self._carbon is not None:
            return True
        try:
            carbon = c.CDLL("/System/Library/Frameworks/Carbon.framework/Carbon")

            class EventTypeSpec(c.Structure):
                _fields_ = [("eventClass", c.c_uint32), ("eventKind", c.c_uint32)]

            class EventHotKeyID(c.Structure):
                _fields_ = [("signature", c.c_uint32), ("id", c.c_uint32)]

            handler_type = c.CFUNCTYPE(c.c_int32, c.c_void_p, c.c_void_p, c.c_void_p)
            get_target = carbon.GetApplicationEventTarget
            get_target.restype = c.c_void_p

            install = carbon.InstallEventHandler
            install.argtypes = [c.c_void_p, handler_type, c.c_uint32,
                                c.POINTER(EventTypeSpec), c.c_void_p, c.POINTER(c.c_void_p)]
            install.restype = c.c_int32

            get_param = carbon.GetEventParameter
            get_param.argtypes = [c.c_void_p, c.c_uint32, c.c_uint32, c.c_void_p,
                                  c.c_size_t, c.c_void_p, c.c_void_p]
            get_param.restype = c.c_int32

            register = carbon.RegisterEventHotKey
            register.argtypes = [c.c_uint32, c.c_uint32, EventHotKeyID,
                                 c.c_void_p, c.c_uint32, c.POINTER(c.c_void_p)]
            register.restype = c.c_int32

            unregister = carbon.UnregisterEventHotKey
            unregister.argtypes = [c.c_void_p]
            unregister.restype = c.c_int32

            k_direct = _fourcc("----")
            k_hkid = _fourcc("hkid")
            k_sig = _fourcc("APBM")

            @handler_type
            def on_hotkey(_next, event, _user):
                hk_id = EventHotKeyID()
                status = get_param(event, k_direct, k_hkid, None,
                                   c.sizeof(hk_id), None, c.byref(hk_id))
                if status == 0 and hk_id.signature == k_sig:
                    queue = self._queues.get(hk_id.id)
                    if queue is not None:
                        queue.put("toggle")
                return 0

            spec = EventTypeSpec(_fourcc("keyb"), 6)  # kEventHotKeyPressed
            href = c.c_void_p()
            if install(get_target(), on_hotkey, 1, c.byref(spec), None, c.byref(href)) != 0:
                return False

            self._callback = on_hotkey
            self._handler_ref = href
            self._EventHotKeyID = EventHotKeyID
            self._get_target = get_target
            self._register = register
            self._unregister = unregister
            self._sig = k_sig
            self._carbon = carbon
            return True
        except Exception:  # noqa: BLE001
            return False

    def register(self, binding_id, combo, events):
        with self._lock:
            if not self._ensure_loaded():
                return None
            for other_id, (other_combo, _) in self._active.items():
                if other_id != binding_id and other_combo == combo:
                    return None
            *mods, key = combo.split("+")
            vk = _MAC_KEY_TO_VK.get(key)
            if vk is None:
                return None
            flags = sum(_MAC_MODIFIERS[mod] for mod in mods)
            hk_id = self._EventHotKeyID(self._sig, binding_id)
            ref = c.c_void_p()
            status = self._register(vk, flags, hk_id, self._get_target(), 0, c.byref(ref))
            if status != 0 or not ref.value:
                return None
            self._queues[binding_id] = events
            self._active[binding_id] = (combo, ref)
            return ref

    def unregister(self, binding_id, ref):
        with self._lock:
            if self._carbon is None or not ref:
                return
            try:
                self._unregister(ref)
            finally:
                current = self._active.get(binding_id)
                if current and current[1].value == ref.value:
                    self._active.pop(binding_id, None)
                    self._queues.pop(binding_id, None)


_MAC_MANAGER = _MacCarbonManager()


class _MacBinding:
    def __init__(self, combo, events, binding_id):
        self.combo = combo
        self.binding_id = binding_id
        self._ref = _MAC_MANAGER.register(binding_id, combo, events)
        self.registered = self._ref is not None

    def close(self):
        if self._ref is not None:
            _MAC_MANAGER.unregister(self.binding_id, self._ref)
            self._ref = None


class GlobalHotkey:
    def __init__(self, binding_id=1):
        self.binding_id = binding_id
        self.events = SimpleQueue()
        self.binding = None

    def start(self, combo):
        combo = parse_hotkey(combo)
        if combo is None:
            return False
        if self.binding and self.binding.combo == combo:
            return True
        if sys.platform == "darwin":
            replacement = _MacBinding(combo, self.events, self.binding_id)
            if not replacement.registered:
                return False
            self.stop()
            self.binding = replacement
            return True
        if sys.platform != "win32":
            return False
        replacement = _Binding(combo, self.events, self.binding_id)
        replacement.start()
        replacement.ready.wait()
        if not replacement.registered:
            replacement.join()
            return False
        self.stop()
        self.binding = replacement
        return True

    def stop(self):
        if self.binding:
            self.binding.close()
            self.binding = None


class _Binding(Thread):
    def __init__(self, combo, events, binding_id):
        super().__init__(daemon=True, name="悬浮窗快捷键")
        self.binding_id = binding_id
        self.combo = combo
        self.events = events
        self.ready = Event()
        self.registered = False
        self.thread_id = None

    def run(self):
        try:
            bind, user = capture.bind, capture.user
            peek = bind(user, "PeekMessageW", w.BOOL, c.POINTER(w.MSG), w.HWND, w.UINT, w.UINT, w.UINT)
            receive = bind(user, "GetMessageW", w.BOOL, c.POINTER(w.MSG), w.HWND, w.UINT, w.UINT)
            register = bind(user, "RegisterHotKey", w.BOOL, w.HWND, c.c_int, w.UINT, w.UINT)
            unregister = bind(user, "UnregisterHotKey", w.BOOL, w.HWND, c.c_int)
            msg = w.MSG()
            peek(c.byref(msg), None, 0, 0, 0)
            self.thread_id = capture.thread_id()
            *mods, key = self.combo.split("+")
            flags = 0x4000 | sum(MODIFIERS[mod] for mod in mods)  # MOD_NOREPEAT
            virtual_key = ord(key) if len(key) == 1 else 0x6F + int(key[1:])
            self.registered = bool(register(None, self.binding_id, flags, virtual_key))
        finally:
            self.ready.set()
        if self.registered:
            try:
                while receive(c.byref(msg), None, 0, 0) > 0:
                    if msg.message == WM_HOTKEY and msg.wParam == self.binding_id:
                        self.events.put("toggle")
            finally:
                unregister(None, self.binding_id)

    def close(self):
        if self.is_alive():
            self.ready.wait(2)  # 线程刚起还没拿到 thread_id 时，等它注册完再发退出消息
        if self.is_alive() and self.thread_id:
            post = capture.bind(capture.user, "PostThreadMessageW", w.BOOL,
                                w.DWORD, w.UINT, w.WPARAM, w.LPARAM)
            post(self.thread_id, WM_QUIT, 0, 0)
        if self.ident is not None:
            self.join(2)  # 守护线程：万一消息丢了也不让关闭/改快捷键卡死
