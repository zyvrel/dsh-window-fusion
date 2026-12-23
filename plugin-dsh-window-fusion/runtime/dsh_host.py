# -*- coding: utf-8 -*-
"""多 AI 客户端「切换器」——不是融合，是共用一块舞台。

每个客户端仍然是它自己那个完整的独立窗口，我们不碰它的样式、不抱养、不做无边框化。
胶囊标签栏只做三件事：

    1. 把当前选中的那个窗口摆到 DSH 内容区的同一位置、同一尺寸
    2. 把它提到前台（SetForegroundWindow），输入焦点直接给它
    3. 其余成员一律 SW_HIDE 藏起来

为什么这样比"真融合"稳：
    · 不再每次心跳都 SetWindowPos 抢 z 序 —— 频闪就是这么来的
    · 不再有那条盖住客户区顶部的隐形拖拽带 —— 它会吃掉前 56px 的点击，
      表现就是"子窗口点不动"
    · 不再剥标题栏改样式 —— 输入法、圆角阴影、拖拽、DPI 全是它原生的
    · 从属窗口关系（owner = DSH）保证它稳定压在 DSH 之上，无需任何轮询干预

代价：同一时刻只显示一个客户端，这不叫融合，叫切换。要的就是这个。
"""
from __future__ import annotations

import base64
import ctypes
import json
import os
import socket
import socketserver
import sys
import threading
import time
from ctypes import wintypes as wt

import layered
import w32ui
import win32 as w


def _enable_dpi() -> None:
    """Per-Monitor V2 感知，和被接管的 Chromium 窗口保持同一 DPI 模式。

    必须在创建任何窗口之前设置；否则高缩放屏上会出现模糊、尺寸错位。
    （standalone 版 fusion.py 里有同样的引导，伴生进程之前漏了。）
    """
    try:
        if ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            return
    except (AttributeError, OSError):
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except (AttributeError, OSError):
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except OSError:
            pass


_enable_dpi()

_AI_HINTS = (
    "chatgpt", "claude", "gemini", "grok", "copilot", "perplexity", "doubao",
    "豆包", "workbuddy", "zcode", "cherry", "chatbox", "chatwise", "lmstudio",
    "cursor", "windsurf", "antigravity", "deepseek", "kimi", "tongyi", "qwen",
    "monica", "sider", "poe", "you.com", "character", "notion",
)

# 这些是同名家族的辅助进程（启动器、崩溃上报、渲染子进程），不是能用的客户端窗口
_HELPER_HINTS = ("launcher", "crashpad", "crash", "handler", "helper", "updater",
                 "update", "setup", "service", "reporter", "render", "gpu", "tray")

# 明确不收录的可执行文件（子串匹配，全小写）。
# antigravity-hans 是独立安装的一份"简体中文版"，和 Antigravity 主客户端
# 是两个程序，收进来等于多一个重复入口，所以显式排除。
_EXCLUDE_EXES = ("antigravity-hans", "workbuddy-cu")

BUILD = "2026-12-23.12"

STATE_DIR = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"),
                         "AIWindowFusion")
CTRL_FILE = os.path.join(STATE_DIR, "dsh_host.json")

NUB_H = 30
STRIP_H = 30
STRIP_GAP = 4
TAB_PAD = 14
# 静止时慢轮询，拖窗口时切快 —— 拖拽是唯一需要跟手的地方。
IDLE_MS = 40
FAST_MS = 8
FAST_HOLD = 0.5
NUB_MIN_W = 44
BAND_H = 56

MAGIC_BG = (0x26, 0x26, 0x2F)
TAB_H_SAFE = 30

# 左侧边缘自动弹出的窗口切换卡片（仅 sidebar 布局）
EDGE_HOT_PX = 10
EDGE_W = 92
EDGE_ICON_PX = 128
EDGE_HIDE_DELAY = 0.35
EDGE_SHOW_SEC = 0.16
EDGE_HIDE_SEC = 0.12
EDGE_HOVER_SEC = 0.24
EDGE_HOVER_SCALE = 1.2
UI_BASE_DPI = 120.0      # the 125%-scaled screen the layout was tuned on
UI_SCALE_MIN = 0.8
UI_SCALE_MAX = 2.0

# ---------------------------------------------------------------- 全局快捷键
# RegisterHotKey 用到的修饰键 + 主键。MOD_NOREPEAT 防止按住时来回刷。
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000
HOTKEY_ID = 0x51F7
DEFAULT_HOTKEY = "Ctrl+Alt+X"
_HOTKEY_MODS = {
    "ctrl": MOD_CONTROL, "control": MOD_CONTROL,
    "alt": MOD_ALT, "shift": MOD_SHIFT,
    "win": MOD_WIN, "windows": MOD_WIN, "super": MOD_WIN, "meta": MOD_WIN,
}
_HOTKEY_KEYS = {
    "tab": 0x09, "space": 0x20, "enter": 0x0D, "return": 0x0D,
    "esc": 0x1B, "escape": 0x1B, "backspace": 0x08,
    "insert": 0x2D, "ins": 0x2D, "delete": 0x2E, "del": 0x2E,
    "home": 0x24, "end": 0x23,
    "pageup": 0x21, "pgup": 0x21, "pagedown": 0x22, "pgdn": 0x22,
    "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
    "`": 0xC0, "minus": 0xBD, "-": 0xBD, "=": 0xBB,
    "[": 0xDB, "]": 0xDD, "\\": 0xDC,
    ";": 0xBA, "'": 0xDE, ",": 0xBC, ".": 0xBE, "/": 0xBF,
}


def _parse_hotkey(spec: str):
    """把 'Ctrl+Alt+X' 解析成 (modifiers, virtual-key)。

    支持字母/数字、F1-F24 和常用命名键；至少需要一个修饰键，避免误触。
    返回的 modifiers 已带 MOD_NOREPEAT。格式不对时抛 ValueError，由调用方记日志。
    """
    parts = [p.strip() for p in (spec or "").split("+")]
    if not parts or any(not p for p in parts):
        raise ValueError("热键格式应为 Ctrl+Alt+X")
    mods, vk = 0, None
    for part in parts:
        low = part.lower()
        if low in _HOTKEY_MODS:
            mods |= _HOTKEY_MODS[low]
            continue
        if vk is not None:
            raise ValueError("只能有一个主键: %s" % spec)
        if len(part) == 1 and part.isascii() and part.isalnum():
            vk = ord(part.upper())
        elif low.startswith("f") and low[1:].isdigit() and 1 <= int(low[1:]) <= 24:
            vk = 0x70 + int(low[1:]) - 1
        elif low in _HOTKEY_KEYS:
            vk = _HOTKEY_KEYS[low]
        else:
            raise ValueError("不认识的键: %s" % part)
    if vk is None:
        raise ValueError("缺少主键: %s" % spec)
    if mods == 0:
        raise ValueError("全局快捷键至少需要一个修饰键: %s" % spec)
    return mods | MOD_NOREPEAT, vk


def _load_json(path, default):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _save_json(path, data):
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
    except OSError:
        pass


def _log(msg: str) -> None:
    try:
        with open(os.path.join(STATE_DIR, "plugin.log"), "a", encoding="utf-8") as f:
            f.write("[host] " + msg + "\n")
    except OSError:
        pass


# 标签上显示什么：用客户端自己的名字，不要拿整条窗口标题
# （豆包那种标题是「关闭窗口、移除横幅并实现多AI客户端统一窗口插件 - 豆包」，
#   塞进胶囊直接撑成一条横幅）。
NAME_ALIAS = {
    "doubao": "豆包",
    "zcode": "ZCode",
    "chatgpt": "ChatGPT",
    "claude": "Claude",
    "gemini": "Gemini",
    "workbuddy": "WorkBuddy", "workbuddy-app": "WorkBuddy",
    "cursor": "Cursor",
    "weixin": "微信",
    "wechat": "微信",
    "qq": "QQ",
    "code": "VSCode",
    "code - insiders": "VSCode",
}


def _short_name(m) -> str:
    base = os.path.splitext((m.proc or "").strip())[0].lower()
    if base in NAME_ALIAS:
        return NAME_ALIAS[base]
    if base and base not in ("applicationframehost", "unknown"):
        return base[:14]
    return (m.title or "窗口").strip()[:14]


def _pretty_proc_name(proc: str) -> str:
    """Friendly process label for the add/remove picker."""
    raw = (proc or "").strip()
    base = os.path.splitext(raw)[0]
    return NAME_ALIAS.get(base.lower(), base or raw or "客户端")


def find_dsh_window(pid: int = 0) -> int:
    best = 0
    best_area = 0
    for wi in w.enumerate_windows():
        if pid and wi.pid != pid:
            continue
        if not pid and "deepseek harness" not in wi.proc.lower():
            continue
        if not wi.title.strip():
            continue
        area = (wi.rect.right - wi.rect.left) * (wi.rect.bottom - wi.rect.top)
        if area > best_area:
            best_area = area
            best = wi.hwnd
    return best


class Member:
    __slots__ = ("hwnd", "title", "proc", "state", "visible")

    def __init__(self, hwnd, title, proc, state):
        self.hwnd = hwnd
        self.title = title
        self.proc = proc
        self.state = state
        self.visible = False


class DshHost:
    def __init__(self, dsh_hwnd: int, hotkey: str = DEFAULT_HOTKEY,
                 layout: str = "floating"):
        self.dsh = dsh_hwnd
        self._hotkey_spec = hotkey
        self._hotkey_ok = False
        self._pending_hotkey = None
        self._layout = layout if layout in ("sidebar", "floating") else "floating"
        self._nub_enabled = self._layout != "sidebar"
        self._pending_layout = None
        self._edge = None
        self._edge_visible = False
        self._edge_rect = None
        self._edge_sig = None
        self._edge_geom = None
        self._edge_leave_at = 0.0
        self._edge_anchor_y = 0
        self._edge_offset = 0
        self._edge_count = 0
        self._edge_hits = None
        self._edge_icon_cache = {}
        self._settings_request_at = 0.0
        self._edge_phase = "hidden"   # hidden -> in -> shown -> out -> hidden
        self._edge_anim_start = 0.0
        self._edge_scales = []
        self._edge_scale_from = []
        self._edge_scale_to = []
        self._edge_scale_at = []
        self._edge_hover = -1
        self._edge_footer_hover = False
        self._edge_active = 0
        self._edge_labels = []
        self._edge_icons = []
        self._edge_last_frame = 0.0
        self._edge_opacity = 1.0
        self._edge_slide = 0.0
        self._edge_ui_scale = 1.0
        self.members: list[Member] = []
        self.active = 0
        self._closing = False
        self._last_client = None
        self._nub_sig = None
        self._nub_w = NUB_MIN_W
        self._strip_geo = None
        self._drop_on = False
        self._drop_sz = (layered.PICKER_WIDTH, 60)
        self._drop_opened_at = 0.0
        self._drop_ui_scale = 1.0
        self._dd_rows = []
        self._pick_out = ""
        self._last_pos = (600, 300)

        # 隐藏的宿主小窗口，只用来承载消息循环
        self.root = w32ui.Wnd(topmost=False, noactivate=True,
                              on_timer=lambda: self._tick(),
                              on_hotkey=self._on_hotkey)
        self.root.move(-2000, -2000, 1, 1, show=False)
        self._pump_hwnd = self.root.hwnd

        self._build_nub()
        self._register_hotkey(hotkey)

        self._drop = w32ui.Wnd(topmost=True, layered=True, noactivate=False,
                               on_press=lambda x, y: self._drop_click(x, y))
        self._drop.show(False)

        # 切换器模式不再需要那条挡在客户区顶部的隐形拖拽带：
        # 它盖住成员窗口前 56px，鼠标点下去命中的是它而不是对方，表现为"子窗口不可用"。
        self._geom_sig = None
        self._ticks = 0
        self._tick_ms = IDLE_MS
        self._fast_until = 0.0
        self._move_hook = None
        # 整组拖拽 / 拖拽期省重绘所需的状态
        self._minimized = False
        self._need_redraw = 0
        self._syncing = False
        self._last_rects = {}
        self._user_resizing = False
        self._group_size = None
        self._member_set = set()

        self._recover()
        self._start_pump()
        self._install_move_hook()

    # ------------------------------------------------------------ 消息泵
    def _start_pump(self):
        def _beat():
            # 注意：退出条件不能用 _closing——否则一旦 quit 置位，心跳立刻停摆，
            # 主线程再也收不到 WM_TIMER，_tick 跑不到，WM_QUIT 就发不出来。
            # 只要 pump 窗口还在，就继续喂定时器；退出由 _tick 里的 WM_QUIT 收尾。
            while w.user32.IsWindow(self._pump_hwnd):
                try:
                    w.user32.PostMessageW(self._pump_hwnd, 0x0113, 0, 0)
                except Exception:
                    pass
                time.sleep(max(self._tick_ms, 8) / 1000.0)

        threading.Thread(target=_beat, daemon=True).start()

    # ------------------------------------------------------------ 标签栏
    def _build_nub(self):
        # noactivate=False 是必须的：点了胶囊，本进程才拿到前台权限，
        # 后面 SetForegroundWindow(成员) 才不会被打回。
        self._nub = w32ui.Wnd(topmost=False, layered=True, noactivate=False,
                              on_press=self._on_strip_press, show=self._nub_enabled)
        self._nub_hwnd = self._nub.hwnd
        try:
            w.set_owner(self._nub_hwnd, self.dsh)
        except Exception:
            pass
        self._paint_nub(force=True)

    def _tabs(self):
        out = [("DeepSeek Harness", self.active == 0)]
        for i, m in enumerate(self.members, start=1):
            out.append((_short_name(m), self.active == i))
        return out

    def _segments(self):
        segs, x = [], 6
        for i, (label, active) in enumerate(self._tabs()):
            has_close = i > 0
            wpx = max(layered.measure_text(label) + TAB_PAD + (18 if has_close else 0), 64)
            close_x = (x + wpx - 12) if has_close else None
            segs.append((x, x + wpx, label, active, close_x, False))
            x += wpx + 2
        segs.append((x, x + 26, "", False, None, True))
        return segs, x + 30

    def _row_label(self, row) -> str:
        _win, title, name, *_rest = row
        t2 = (title or "").strip()
        if t2 and t2.lower() != name.lower():
            return f"{name}   {t2[:30]}"
        return name

    def _on_strip_press(self, x: int, y: int):
        self._do_click(x)

    def _do_click(self, x: int):
        try:
            segs, _total = self._segments()
            for i, seg in enumerate(segs):
                x0, x1, _label, _active, close_x, is_plus = seg
                if is_plus:
                    if x0 <= x <= x1:
                        self.open_picker()
                        return
                    continue
                if close_x and abs(x - close_x) <= 14:
                    self.close_member(i)
                    return
                if x0 <= x <= x1:
                    self.activate(i)
                    return
        except Exception as exc:
            _log(f"click error {exc!r}")

    # ------------------------------------------------------------ 绘制
    def _strip_pos(self):
        r = w.rect_of(self.dsh)
        if w.user32.IsIconic(self.dsh) or r.left <= -10000:
            base_l, base_t = self._last_pos
        else:
            base_l, base_t = r.left, r.top
            self._last_pos = (base_l, base_t)
        y = base_t - STRIP_H - STRIP_GAP
        if y < 0:
            y = base_t + TAB_H_SAFE
        return base_l + 8, y

    def _paint_nub(self, force: bool = False):
        """重画标签栏内容。

        关键：**移动**和**重绘**必须分开。
        旧实现把位置也放进缓存签名，于是拖 DSH 时每一帧签名都变，
        每帧都跑一次 GDI 文字渲染 + UpdateLayeredWindow —— 这就是掉帧的来源。
        位置变了只用 MoveWindow（分层窗口内容会跟着走，不需要重画）。
        """
        if not self._nub_enabled:
            return
        segs, total = self._segments()
        self._nub_w = total
        try:
            x, y = self._strip_pos()
            geo = (x, y, self._nub_w, STRIP_H)
            if self._strip_geo != geo:
                self._nub.move(*geo)
                self._strip_geo = geo
            paint_sig = (self._nub_w, STRIP_H, tuple(segs))
            if not force and paint_sig == getattr(self, "_nub_sig", None):
                return
            self._nub_sig = paint_sig
            layered.paint_strip(self._nub.hwnd, self._nub_w, STRIP_H, segs)
        except Exception:
            pass
    def _place_nub(self):
        try:
            gone = (bool(w.user32.IsIconic(self.dsh))
                    or not w.user32.IsWindowVisible(self.dsh))
            if gone:
                # DSH 最小化/隐藏时，成员也跟着消失，别让客户端窗口孤零零浮在桌面上
                for m in self.members:
                    self._hide_member(m)
                if self._nub_enabled:
                    self._nub.show(False)
                self._close_drop()
                return
            if self._nub_enabled:
                self._nub.show(True)
        except Exception:
            pass
        if self._nub_enabled:
            self._paint_nub()

    # ------------------------------------------------------------ 内容区
    def _content_rect(self):
        """CSH 内容区在屏幕上的矩形。"""
        cw, ch = w.client_size(self.dsh)
        ox, oy = w.client_origin(self.dsh)
        return ox, oy, cw, ch

    def hit_target(self, hwnd: int):
        if not hwnd:
            return None
        if hwnd in (self.dsh, getattr(self._nub, "hwnd", 0)):
            return self.dsh
        if w.get_pid(hwnd) == w.get_pid(self.dsh):
            return self.dsh
        return None

    # ------------------------------------------------------------ 收编
    def adopt_window(self, hwnd: int) -> bool:
        """把窗口登记进切换列表，并去掉它的标题栏/边框。

        视觉上和真融合一模一样：内容铺满 DSH 内容区，没有标题栏、没有黑边。
        但技术上它仍是独立顶层窗口 —— 不做 SetParent，不改 WS_CHILD，
        所以输入法、三键、拖拽、DPI 全是它自己原生的。
        """
        if not hwnd or hwnd == self.dsh:
            return False
        for i, m in enumerate(self.members, start=1):
            if m.hwnd == hwnd:
                # 已经在列表里：再 add 一次就是「切到它」，不是静默失败。
                self.activate(i)
                return True
        if w.get_pid(hwnd) == os.getpid():
            return False
        if w.is_system_window(hwnd):
            return False
        if not w.user32.IsWindowVisible(hwnd):
            # 最小化/隐藏的窗口先复原再收。
            # 用户是从下拉里选中它的，意思就是要用它，不能一句"不可见"就把请求丢掉。
            try:
                # 异步显示：同步 ShowWindow 会在对方线程忙时把我们的主线程卡住
                w.show_async(hwnd, 9 if w.user32.IsIconic(hwnd) else 5)
                for _ in range(20):
                    time.sleep(0.05)
                    if w.user32.IsWindowVisible(hwnd):
                        break
            except Exception:
                pass
            if not w.user32.IsWindowVisible(hwnd):
                _log(f"still invisible after restore {hex(hwnd)}")
                return False
        st = w.capture_state(hwnd)
        proc = w.proc_name(hwnd)
        try:
            w.strip_frame(hwnd)
        except Exception as exc:
            _log(f"strip_frame fail {exc!r}")
            return False
        m = Member(hwnd, w.get_title(hwnd), proc, st)
        # 从属窗口：永远压在 DSH 之上，但压不住 DSH 上方的其它程序。
        # 有了这层关系就不用每拍 SetWindowPos 抢 z 序 —— 频闪正是那么来的。
        self.members.append(m)
        self._refresh_member_set()
        self._journ()
        self.activate(len(self.members))
        return True

    # ------------------------------------------------------------ 切换
    def activate(self, idx: int):
        """切换器核心：先把其它成员藏起来，再摆好并激活当前这个。

        顺序很重要：
          1. 先把 DSH 这一组窗口整体提到 z 序最前
             —— 从属窗口只保证「在自己宿主之上」，压不过别的程序。
                少了这一步，客户端窗口会被桌面上任何一个别的窗口盖住，
                点下去命中的是那个窗口，表现就是「加进来了但点不动」。
          2. 先藏其它成员，再显当前成员（中间不存在两个窗口抢同一块区域的瞬间）
        """
        idx = max(0, min(idx, len(self.members)))
        self.active = idx
        for i, m in enumerate(self.members, start=1):
            if i != idx:
                self._hide_member(m)
        self._raise_group()
        if idx == 0:
            self._force_foreground(self.dsh)
        else:
            self._show_member(self.members[idx - 1])
        self._paint_nub(force=True)

    def _raise_group(self):
        """把 DSH 提到非置顶窗口的最前。从属成员会随之一起浮上来。

        只在切换这一下做一次，不做轮询 —— 轮询正是频闪的来源。
        """
        try:
            w.user32.SetWindowPos(self.dsh, 0, 0, 0, 0, 0,      # 0 = HWND_TOP
                                  w.SWP_NOMOVE | w.SWP_NOSIZE | w.SWP_NOACTIVATE)
        except Exception:
            pass

    def _show_member(self, m: Member):
        if not w.user32.IsWindow(m.hwnd):
            return
        # DSH 自己最小化时，它的客户区是 144x20 这种垃圾值（窗口被挪到 -32000），
        # 照着它摆成员，成员就跟着飞到屏幕外 —— 表现就是"加进来了但看不见/点不动"。
        # 所以先把 DSH 恢复回来，再取内容区。
        try:
            if w.user32.IsIconic(self.dsh):
                w.user32.ShowWindow(self.dsh, 9)      # SW_RESTORE
                time.sleep(0.05)
        except Exception:
            pass
        ox, oy, cw, ch = self._content_rect()
        if cw < 200 or ch < 150 or ox < -10000 or oy < -10000:
            _log(f"show skip: bad content rect {(ox, oy, cw, ch)}")
            return
        try:
            if w.user32.IsIconic(m.hwnd):
                w.user32.ShowWindow(m.hwnd, 9)          # SW_RESTORE
            if w.user32.IsZoomed(m.hwnd):
                w.user32.ShowWindow(m.hwnd, 9)
            # HWND_TOP + 从属关系：一次到位，之后不再干预 z 序。
            mw, mh = cw, ch                    # 永远铺满主窗口内容区
            w.place_async(m.hwnd, ox, oy, mw, mh)
            self._kick_repaint(m.hwnd, mw, mh)
            # 异步摆放是投递进队列的，WM_SIZE 可能先到、尺寸还没落地。
            # 延迟再补一次，确保客户端按最终尺寸重新布局。
            threading.Timer(0.9, lambda h=m.hwnd, ww=mw, hh=mh:
                            self._kick_repaint(h, ww, hh)).start()
            self._last_rects[m.hwnd] = (ox, oy, mw, mh)
            m.visible = True
            # z 序：紧贴在 DSH 上方即可，不要 HWND_TOP —— 那会让客户端压住别的程序
            try:
                w.raise_above(m.hwnd, self.dsh)
            except Exception:
                pass
            self._force_foreground(m.hwnd)
        except Exception as exc:
            _log(f"show fail {exc!r}")

    def _hide_member(self, m: Member):
        try:
            if m.visible and w.user32.IsWindow(m.hwnd):
                w.user32.ShowWindow(m.hwnd, 0)          # SW_HIDE
                m.visible = False
        except Exception:
            pass

    def _force_foreground(self, hwnd: int):
        """把窗口提到前台并给它键盘焦点。

        这里有两个坑，缺一个都会变成"加进来了但点不动"：
          1. 胶囊以前带 WS_EX_NOACTIVATE，点它不会让本进程拿到前台权限，
             于是 SetForegroundWindow 被系统静默拒绝；
          2. 前台锁本身：非前台进程调用 SetForegroundWindow 无效。
        所以先 AttachThreadInput 挂到当前前台线程上，再提；不成再退 SwitchToThisWindow。
        提上去之后立刻 HWND_TOP 一次 —— 前台窗口才真正压得住别的程序。
        """
        u = w.user32
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        cur = k32.GetCurrentThreadId()
        fg = u.GetForegroundWindow()
        tid = u.GetWindowThreadProcessId(fg, None) if fg else 0
        attached = False
        try:
            if tid and tid != cur:
                attached = bool(u.AttachThreadInput(cur, tid, True))
            u.BringWindowToTop(hwnd)
            u.SetForegroundWindow(hwnd)
            if u.GetForegroundWindow() != hwnd:
                u.SwitchToThisWindow(hwnd, True)
        except Exception:
            pass
        finally:
            if attached:
                try:
                    u.AttachThreadInput(cur, tid, False)
                except Exception:
                    pass
        try:
            if u.GetForegroundWindow() == hwnd:
                u.SetWindowPos(hwnd, 0, 0, 0, 0, 0,
                               w.SWP_NOMOVE | w.SWP_NOSIZE | w.SWP_NOACTIVATE)
        except Exception:
            pass

    # ------------------------------------------------------------ 位置跟随
    def _geom(self):
        try:
            cw, ch = w.client_size(self.dsh)
            ox, oy = w.client_origin(self.dsh)
            return (ox, oy, cw, ch)
        except Exception:
            return None

    def _get_ui_scale(self) -> float:
        """Effective scale relative to the 120-DPI design baseline.

        With Per-Monitor V2 this follows the monitor the DSH window is on.
        The 120-DPI baseline keeps today's 125%-scaled screen pixel-identical;
        100% screens get x0.8, 150% x1.2, 200% x1.6.
        """
        try:
            dpi = int(w.user32.GetDpiForWindow(self.dsh) or 0)
        except Exception:
            dpi = 0
        if dpi <= 0:
            dpi = 96
        return max(UI_SCALE_MIN, min(UI_SCALE_MAX, round(dpi / UI_BASE_DPI, 4)))

    def _set_tick(self, ms: int):
        """切换轮询间隔。静止 40ms；一旦发现几何在动就切 8ms 兜底。

        真正的跟手靠 _install_move_hook 的即时事件，轮询只是保底
        （事件钩子在某些拖动路径上可能不派发）。
        实际节拍由 _start_pump 的投递线程读 _tick_ms 决定，这里只改数值，
        不去动系统定时器 —— 两条节拍打架正是以前那种说不清的抖。
        """
        self._tick_ms = ms

    def _install_move_hook(self):
        """DSH 一动就立刻跟，不等下一拍。

        EVENT_OBJECT_LOCATIONCHANGE 在窗口移动/缩放时由系统派发到我们线程的队列，
        比 8ms 轮询更早、更准 —— 拖拽时成员窗口就不会在后面拖出一条缝。
        """
        try:
            EventProc = ctypes.WINFUNCTYPE(None, wt.HANDLE, wt.DWORD, wt.HWND,
                                           wt.LONG, wt.LONG, wt.DWORD, wt.DWORD)
            u = w.user32
            u.SetWinEventHook.argtypes = [wt.DWORD, wt.DWORD, wt.HMODULE, EventProc,
                                          wt.DWORD, wt.DWORD, wt.DWORD]
            u.SetWinEventHook.restype = wt.HANDLE
            u.UnhookWinEvent.argtypes = [wt.HANDLE]

            @EventProc
            def _cb(_hook, _event, hwnd, idobj, _idchild, _tid, _t):
                try:
                    if idobj != 0 or not hwnd:
                        return
                    h = int(hwnd)
                    if h == self.dsh:
                        self._follow()
                    elif h in self._member_hwnds():
                        self._group_follow(h)
                except Exception:
                    pass

            if self._move_hook:
                try:
                    u.UnhookWinEvent(wt.HANDLE(self._move_hook[0]))
                except Exception:
                    pass
                self._move_hook = None
            h = u.SetWinEventHook(0x800B, 0x800B, None, _cb, 0, 0, 0)  # 全进程，回调里再筛
            if h:
                self._move_hook = (h, _cb)
                _log("move hook ok")
        except Exception as exc:
            _log(f"move hook fail {exc!r}")

    def _follow(self):
        """DSH 被移动/缩放/最小化时才跟着摆一次。

        用几何签名比对，静止时不做任何窗口操作 —— 这是不闪的关键。
        两个必须处理的状态：
          - DSH 最小化：成员也得藏起来，否则桌面上会漂一块"没人管的窗口"；
          - DSH 还原：成员会被系主窗口一起最小化（坐标停在 -32000），
            必须主动 SW_RESTORE 再摆位，不然它永远回不到内容区。
        """
        if getattr(self, "_syncing", False):
            return          # 整组拖拽中，位置由 _group_follow 负责，别抢
        if getattr(self, "_user_resizing", False):
            # 用户正在拉某个客户端的边框缩放，这时候去摆它会打架、频闪
            if not (w.user32.GetAsyncKeyState(0x01) & 0x8000):
                self._user_resizing = False
            else:
                return
        g = self._geom()
        if g is None:
            return
        iconic = bool(w.user32.IsIconic(self.dsh))
        dragging = bool(w.user32.GetAsyncKeyState(0x01) & 0x8000)
        sig = (g, iconic)
        if sig == self._geom_sig and not dragging:
            if time.time() >= self._fast_until and self._edge_phase == "hidden":
                self._set_tick(IDLE_MS)
            return
        # 几何在动：接下来半秒进入快轮询，拖到哪成员跟到哪，不留缝。
        self._geom_sig = sig
        self._fast_until = time.time() + FAST_HOLD
        self._set_tick(FAST_MS)
        if not (0 < self.active <= len(self.members)):
            return
        m = self.members[self.active - 1]
        if not w.user32.IsWindow(m.hwnd):
            return
        if iconic:
            if m.visible:
                self._hide_member(m)
            return
        ox, oy, cw, ch = g
        if cw <= 0 or ch <= 0:
            return
        if not m.visible:
            self._show_member(m)
            return
        try:
            if w.user32.IsIconic(m.hwnd):
                w.user32.ShowWindow(m.hwnd, 9)      # SW_RESTORE
            # 只按 DSH 内容区原点的位移平移，**保留成员自己的尺寸**。
            # 用户手动拉过的尺寸必须留下来，否则一拖 DSH 就被打回铺满。
            # 客户端永远跟随主窗口内容区的大小和位置。
            # 用户可以临时拉一下客户端边框，但下次主窗口尺寸/位置一变就会被同步回来。
            cur = w.rect_of(m.hwnd)
            if (cur.left, cur.top, cur.right - cur.left, cur.bottom - cur.top) == (ox, oy, cw, ch):
                return
            if w.user32.GetAsyncKeyState(0x01) & 0x8000:
                w.place_async(m.hwnd, ox, oy, cw, ch)
            else:
                w.user32.SetWindowPos(m.hwnd, 0, ox, oy, cw, ch,
                                      w.SWP_NOACTIVATE | w.SWP_NOZORDER)
        except Exception:
            pass

    def _minimize_sync(self):
        """最小化只用一个点：任何一个最小化，整组一起缩回任务栏。

        成员是工具窗口，不占任务栏；所以统一让 DSH 去最小化，
        成员全部 SW_HIDE —— 不会在桌面上留一条"长条"。
        """
        try:
            dsh_iconic = bool(w.user32.IsIconic(self.dsh))
            member_iconic = any(
                m.visible and w.user32.IsWindow(m.hwnd) and w.user32.IsIconic(m.hwnd)
                for m in self.members)
            if member_iconic and not dsh_iconic:
                # 用户在某个客户端上点了最小化 → 整组一起下去
                for m in self.members:
                    if w.user32.IsWindow(m.hwnd) and w.user32.IsIconic(m.hwnd):
                        w.user32.ShowWindow(m.hwnd, 9)      # 先复原，免得留个图标条
                    self._hide_member(m)
                w.show_async(self.dsh, 6)                    # SW_MINIMIZE
                self._minimized = True
            elif dsh_iconic and not getattr(self, "_minimized", False):
                for m in self.members:
                    self._hide_member(m)
                self._minimized = True
            elif (not dsh_iconic) and getattr(self, "_minimized", False):
                self._minimized = False
                if 0 < self.active <= len(self.members):
                    self._show_member(self.members[self.active - 1])
        except Exception:
            pass

    def _member_hwnds(self):
        return self._member_set

    def _refresh_member_set(self):
        self._member_set = {m.hwnd for m in self.members}

    def _group_follow(self, hwnd: int):
        """拖动任意一个客户端时，DSH 和其它客户端一起平移。

        和"框选多个图标再拖"同一个模型：所有东西保持相对位置，整体作为一个块移动。
        用增量(dx,dy)驱动，不重新算布局，所以很轻。
        """
        if getattr(self, "_syncing", False):
            return
        # 只有用户真的按着左键拖才算；否则会把我们自己的摆放当成拖动，形成死循环
        if not (w.user32.GetAsyncKeyState(0x01) & 0x8000):
            return
        try:
            r = w.rect_of(hwnd)
        except Exception:
            return
        cur = (r.left, r.top, r.right - r.left, r.bottom - r.top)
        last = self._last_rects.get(hwnd)
        self._last_rects[hwnd] = cur
        if last is None:
            return
        # 尺寸变了 = 用户在拉边框缩放。此时整组不许动，否则就是满屏乱飞。
        # 缩放只在当下生效；下一次主窗口尺寸变化时会被重新同步成主窗口大小。
        if (cur[2], cur[3]) != (last[2], last[3]):
            self._user_resizing = True
            return
        dx, dy = cur[0] - last[0], cur[1] - last[1]
        if dx == 0 and dy == 0:
            return
        if abs(dx) > 600 or abs(dy) > 600:
            return          # 不是拖拽，是程序自己重排，别跟
        self._syncing = True
        try:
            dr = w.rect_of(self.dsh)
            w.user32.SetWindowPos(self.dsh, 0, dr.left + dx, dr.top + dy, 0, 0,
                                  w.SWP_NOSIZE | w.SWP_NOZORDER | w.SWP_NOACTIVATE)
            self._last_rects[self.dsh] = (dr.left + dx, dr.top + dy,
                                         dr.right - dr.left, dr.bottom - dr.top)
            for om in self.members:
                if om.hwnd == hwnd or not w.user32.IsWindow(om.hwnd) or not om.visible:
                    continue
                r2 = w.rect_of(om.hwnd)
                w.user32.SetWindowPos(om.hwnd, 0, r2.left + dx, r2.top + dy, 0, 0,
                                      w.SWP_NOSIZE | w.SWP_NOZORDER | w.SWP_NOACTIVATE)
                self._last_rects[om.hwnd] = (r2.left + dx, r2.top + dy,
                                             r2.right - r2.left, r2.bottom - r2.top)
            self._paint_nub(force=True)
        except Exception:
            pass
        finally:
            self._syncing = False
    def _flush_redraw(self):
        """拖拽结束后把 NOREDRAW 期间省掉的绘制补一次。"""
        h = getattr(self, "_need_redraw", 0)
        if not h:
            return
        try:
            if w.user32.GetAsyncKeyState(0x01) & 0x8000:
                return                      # 还在拖，继续省
            if w.user32.IsWindow(h):
                r = w.rect_of(h)
                w.user32.SetWindowPos(h, 0, r.left, r.top, r.right - r.left,
                                      r.bottom - r.top,
                                      w.SWP_NOACTIVATE | w.SWP_NOZORDER)
        except Exception:
            pass
        self._need_redraw = 0

    def _apply_group_size(self, wpx: int, hpx: int, source_hwnd: int = 0):
        """把所有客户端同步到同一个尺寸。

        用户拉动任意一个客户端的边框，其余客户端立刻变成同样大小；
        之后切换标签、拖窗口都用这个尺寸，不会回退到铺满。
        """
        if wpx < 200 or hpx < 150:
            return
        if self._group_size == (wpx, hpx):
            return
        self._group_size = (wpx, hpx)
        self._syncing = True
        try:
            ox, oy, cw, ch = self._geom() or (0, 0, wpx, hpx)
            for m in self.members:
                if not w.user32.IsWindow(m.hwnd):
                    continue
                if m.hwnd == source_hwnd:
                    self._last_rects[m.hwnd] = (ox, oy, wpx, hpx)
                    continue
                r = w.rect_of(m.hwnd)
                w.place_async(m.hwnd, r.left, r.top, wpx, hpx)
                self._last_rects[m.hwnd] = (r.left, r.top, wpx, hpx)
        except Exception:
            pass
        finally:
            self._syncing = False

    def _sync_group_size(self):
        """盯住活动客户端的尺寸，一变就把整组同步过去。

        不依赖鼠标按键状态：用户拉边框、程序自己改、DPI 变化都能捕获。
        只有"和上次记录不一样"才动手，静止时零开销。
        """
        if getattr(self, "_syncing", False):
            return
        if not (0 < self.active <= len(self.members)):
            return
        m = self.members[self.active - 1]
        if not m.visible or not w.user32.IsWindow(m.hwnd):
            return
        try:
            r = w.rect_of(m.hwnd)
        except Exception:
            return
        cur = (r.left, r.top, r.right - r.left, r.bottom - r.top)
        if cur[2] < 200 or cur[3] < 150:
            return
        last = self._last_rects.get(m.hwnd)
        if last is None:
            self._last_rects[m.hwnd] = cur
            return
        if (cur[2], cur[3]) == (last[2], last[3]):
            return                       # 尺寸没变，什么都不做
        self._last_rects[m.hwnd] = cur
        if self._group_size == (cur[2], cur[3]):
            return
        self._apply_group_size(cur[2], cur[3], m.hwnd)

    def _kick_repaint(self, hwnd: int, wpx: int = 0, hpx: int = 0):
        """让从托盘/隐藏状态恢复的客户端真正把内容画出来。

        Electron/Chromium 类应用在 SW_RESTORE 之后有时只画个外壳，
        中间一片空白 —— 因为它没收到尺寸变化。给它补一个 WM_SIZE
        和一次重绘，强制它重新布局。
        """
        try:
            cw, ch = (wpx, hpx) if wpx > 0 and hpx > 0 else w.client_size(hwnd)
            if cw > 0 and ch > 0:
                w.user32.PostMessageW(hwnd, 0x0005, 0,   # WM_SIZE
                                      ((ch & 0xFFFF) << 16) | (cw & 0xFFFF))
            w.user32.RedrawWindow(hwnd, None, None,
                                  0x0001 | 0x0080 | 0x0100 | 0x0400)
            # RDW_INVALIDATE | RDW_ALLCHILDREN | RDW_UPDATENOW | RDW_FRAME
        except Exception:
            pass

    def _ensure_top(self):
        """活动成员被压到 DSH 下面时补提一次。

        只在"确实不对"时动一次：无条件每拍 SetWindowPos 会和 Chromium
        抢 z 序，那才是频闪的根源。
        """
        if not (0 < self.active <= len(self.members)):
            return
        m = self.members[self.active - 1]
        if not m.visible or not w.user32.IsWindow(m.hwnd):
            return
        try:
            if not w.is_above(m.hwnd, self.dsh):
                w.raise_above(m.hwnd, self.dsh)
        except Exception:
            pass

    def _prune(self):
        """成员自己关掉了，就把标签摘掉，别留一个点了没反应的死标签。"""
        live = [m for m in self.members if w.user32.IsWindow(m.hwnd)]
        if len(live) == len(self.members):
            return
        self.members = live
        self.active = min(self.active, len(self.members))
        self._journ()
        self.activate(self.active)

    # ------------------------------------------------------------ 关闭/移出
    def detach_member(self, index: int):
        """标签上的 ×：还原成独立窗口，程序继续运行（不关应用）。"""
        idx = index - 1
        if not (0 <= idx < len(self.members)):
            return
        m = self.members.pop(idx)
        try:
            w.restore(m.state)
        except Exception:
            pass
        self._journ()
        self.active = min(self.active, len(self.members))
        self.activate(self.active)

    # 兼容旧调用名：× 仍是移出，不再连带关闭应用。
    def close_member(self, index: int):
        """标签上的 x：还原成普通窗口后最小化到任务栏。

        不在桌面留浮窗，也不在状态栏区域留残条 —— 只是变成任务栏上的一个按钮。
        """
        idx = index - 1
        if not (0 <= idx < len(self.members)):
            return
        self._close_drop()
        m = self.members.pop(idx)
        try:
            # show=False：还原样式但全程不露面。
            # 以前是先 SW_SHOW 再 SW_HIDE，中间那一帧就是肉眼看到的"关闭过程"。
            w.restore(m.state, show=False)
        except Exception:
            pass
        try:
            w.show_async(m.hwnd, 0)         # 再兜一层，确保隐藏
        except Exception:
            pass
        self._journ()
        self.active = min(self.active, len(self.members))
        self.activate(self.active)

    def kill_member(self, index: int):
        """先还原，再把应用自己关掉（WM_CLOSE 交给应用处理）。"""
        idx = index - 1
        if not (0 <= idx < len(self.members)):
            return
        m = self.members.pop(idx)
        try:
            w.restore(m.state)
        except Exception:
            pass
        try:
            w.user32.PostMessageW(m.hwnd, 0x0010, 0, 0)
        except Exception:
            pass
        self._journ()
        self.active = min(self.active, len(self.members))
        self.activate(self.active)

    def detach_active(self):
        if not self.active:
            return
        idx = self.active - 1
        m = self.members.pop(idx)
        try:
            w.restore(m.state)
        except Exception:
            pass
        self._journ()
        self.activate(min(idx, len(self.members)))

    def detach_all(self):
        for m in list(self.members):
            try:
                w.restore(m.state)
            except Exception:
                pass
        self.members.clear()
        self._journ()
        self.activate(0)

    # ------------------------------------------------------------ 下拉
    def _rows(self):
        class PE32(ctypes.Structure):
            _fields_ = [("dwSize", wt.DWORD), ("cntUsage", wt.DWORD),
                        ("th32ProcessID", wt.DWORD), ("th32DefaultHeapID", ctypes.c_size_t),
                        ("th32ModuleID", wt.DWORD), ("cntThreads", wt.DWORD),
                        ("th32ParentProcessID", wt.DWORD),
                        ("pcPriClassBase", ctypes.c_long), ("dwFlags", wt.DWORD),
                        ("szExeFile", ctypes.c_char * 260)]

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateToolhelp32Snapshot.restype = wt.HANDLE
        k32.CreateToolhelp32Snapshot.argtypes = [wt.DWORD, wt.DWORD]
        k32.Process32First.argtypes = [wt.HANDLE, ctypes.POINTER(PE32)]
        k32.Process32Next.argtypes = [wt.HANDLE, ctypes.POINTER(PE32)]

        pids = {}
        snap = k32.CreateToolhelp32Snapshot(0x2, 0)
        if snap and int(snap) != -1:
            pe = PE32()
            pe.dwSize = ctypes.sizeof(PE32)
            ok = k32.Process32First(snap, ctypes.byref(pe))
            while ok:
                name = pe.szExeFile.decode("mbcs", "ignore")
                low = name.lower()
                # 只收真正的客户端进程：launcher / crashpad / helper 这类子进程
                # 收进来只会得到一块没有内容的死窗口。
                if (any(k in low for k in _AI_HINTS)
                        and not any(k in low for k in _HELPER_HINTS)
                        and not any(k in low for k in _EXCLUDE_EXES)):
                    pids[int(pe.th32ProcessID)] = name
                ok = k32.Process32Next(snap, ctypes.byref(pe))
            k32.CloseHandle(snap)

        own = w.get_pid(self.dsh)
        own_proc = w.proc_name(self.dsh).lower()
        groups = {}
        for pid, name in pids.items():
            if pid == os.getpid() or pid == own or name.lower() == own_proc:
                continue
            win = self._window_of_pid(pid)
            key = name.lower()
            cur = groups.get(key)
            if cur is None or (win and not cur[0]):
                title = w.get_title(win) if win else ""
                path = w.get_process_path(pid)
                groups[key] = (win, title, name, path)
        out = list(groups.values())
        out.sort(key=lambda t: ((t[0] == 0), t[2].lower()))
        return out[:9]

    def _window_of_pid(self, pid: int) -> int:
        """在一个进程里挑"真正的主窗口"。

        很多 Electron/CEF 客户端同一个 pid 下挂着好几个窗口：
        真正那个可见、有标题；其余是 Chrome_WidgetWin_0 之类的辅助/弹出宿主，
        收编错了就是一块白的、点不动的面板。
        所以这里按「可见 + 有标题 + 面积大」打分，而不是抓到第一个就用。
        """
        best = 0
        try:
            E = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
            u = w.user32
            u.EnumWindows.argtypes = [E, wt.LPARAM]
            skip_cls = ("Windows.UI.Core.CoreWindow", "IME", "MSCTFIME UI",
                        "Base_PowerMessageWindow", "TRAY_CLASS")
            cands = []

            def cb(h, l):
                if w.get_pid(h) != pid:
                    return True
                cls = w.get_class(h)
                if cls in skip_cls:
                    return True
                r = w.rect_of(h)
                area = (r.right - r.left) * (r.bottom - r.top)
                if area < 80 * 60:
                    return True
                score = 0
                if w.user32.IsWindowVisible(h):
                    score += 4
                if (w.get_title(h) or "").strip():
                    score += 2
                if cls == "Chrome_WidgetWin_0":
                    score -= 3          # 多半是辅助窗口
                cands.append((score, area, h))
                return True

            u.EnumWindows(E(cb), 0)
            if cands:
                best = max(cands, key=lambda t: (t[0], t[1]))[2]
        except Exception:
            pass
        return best

    def _picker_items(self, scale: float = 1.0):
        """Rows for the new add/remove panel (icon, friendly name, state, action)."""
        by_hwnd = {m.hwnd: i for i, m in enumerate(self.members, 1)}
        icon_px = max(64, int(round(64 * scale)))
        items = []
        for row in self._dd_rows:
            hwnd, title, name = row[0], row[1], row[2]
            pretty = _pretty_proc_name(name)
            icon = None
            if hwnd:
                px = self._icon_pixels(hwnd, icon_px, layered.DRAWER_IDLE_RGB)
                if px:
                    icon = (icon_px, icon_px, px)
            if by_hwnd.get(hwnd):
                detail, action = "已加入浮窗 · 点击可切换", "remove"
            elif hwnd:
                t = (title or "").strip()
                detail = t[:34] if t and t.lower() != pretty.lower() else "可添加到浮窗"
                action = "add"
            else:
                detail, action = "尚未启动 · 点击启动", "launch"
            items.append({"name": pretty, "detail": detail, "icon": icon, "action": action})
        return items

    def open_picker(self, anchor=None):
        if self._drop_on:
            self._close_drop()
            return
        if anchor is None and not self._nub_enabled:
            return
        self._dd_rows = self._rows()
        scale = self._get_ui_scale()
        wpx = layered.ui_px(layered.PICKER_WIDTH, scale)
        hh = layered.picker_height(len(self._dd_rows), scale)
        if anchor is None:
            x, y = self._strip_pos()
            y += STRIP_H + 2
        else:
            ax, ay, aw, ah = anchor
            g = self._geom() or (0, 0, 0, 0)
            gap_in = layered.ui_px(4, scale)
            gap_vert = layered.ui_px(6, scale)
            gap_screen = layered.ui_px(8, scale)
            x = ax + gap_in
            y = ay + ah + gap_vert
            if g[3] and y + hh > g[1] + g[3] - gap_screen:
                y = ay - hh - gap_vert
            if g[3] and y < g[1] + gap_screen:
                y = g[1] + gap_screen
            if g[2] and x + wpx > g[0] + g[2] - gap_screen:
                x = max(g[0] + gap_screen, g[0] + g[2] - gap_screen - wpx)
        try:
            self._drop.move(x, y, wpx, hh)
            # 画失败就绝不 show：分层窗口没内容时会显示为一块纯黑
            layered.paint_picker(self._drop.hwnd, wpx, hh, self._picker_items(scale), scale)
        except Exception as exc:
            _log(f"paint picker fail {exc!r}")
            self._dd_rows = []
            self._close_drop()
            return
        self._drop_sz = (wpx, hh)
        self._drop_ui_scale = scale
        self._drop_on = True
        self._drop_opened_at = time.monotonic()
        self._drop.show(True)
        try:
            self._force_foreground(self._drop.hwnd)
        except Exception:
            pass

    def _close_drop(self):
        self._drop_on = False
        try:
            self._drop.show(False)
        except Exception:
            pass

    def _drop_click(self, x: int, y: int):
        wpx, hh = self._drop_sz
        scale = getattr(self, "_drop_ui_scale", 1.0)
        for idx, hit in enumerate(layered.picker_hits(wpx, hh, len(self._dd_rows), scale)):
            x0, y0, x1, y1 = hit["row"]
            if not (x0 <= x < x1 and y0 <= y < y1):
                continue
            hwnd = self._dd_rows[idx][0]
            bx0, by0, bx1, by1 = hit["button"]
            in_button = bx0 <= x < bx1 and by0 <= y < by1
            self._close_drop()
            if in_button:
                # The action pill for an adopted window removes it from the dock.
                for mi, m in enumerate(self.members, 1):
                    if m.hwnd == hwnd:
                        self.detach_member(mi)
                        return
                if hwnd:
                    self.adopt_window(hwnd)
                else:
                    self._activate_background(idx)
                return
            if hwnd:
                self.adopt_window(hwnd)
            else:
                self._activate_background(idx)
            return
        self._close_drop()

    def _activate_background(self, idx: int):
        """没有窗口的后台进程：把它拉起来（找不到就直接跳过）。"""
        try:
            row = self._dd_rows[idx]
            name, path = row[2], (row[3] if len(row) > 3 else "")
            import subprocess
            target = path if path and os.path.exists(path) else name
            subprocess.Popen([target], shell=False,
                             creationflags=0x08000000)   # CREATE_NO_WINDOW
        except Exception as exc:
            _log(f"launch {exc!r}")

    def launch_candidate(self, path: str, name: str) -> bool:
        """启动候选列表里没有窗口的后台客户端（只接受刚枚举到的候选）。"""
        try:
            for row in self._rows():
                if row[0]:
                    continue
                if (path and row[3] == path) or (name and row[2] == name):
                    import subprocess
                    target = row[3] if row[3] and os.path.exists(row[3]) else row[2]
                    subprocess.Popen([target], shell=False,
                                     creationflags=0x08000000)   # CREATE_NO_WINDOW
                    return True
            return False
        except Exception as exc:
            _log(f"launch candidate failed: {exc!r}")
            return False

    # ------------------------------------------------------------ 恢复
    def _journ(self):
        w.journal_write([m.state for m in self.members if m.state])

    def _recover(self):
        left = w.journal_read()
        if not left:
            return
        alive = [st for st in left if w.user32.IsWindow(st.hwnd)]
        for st in alive:
            try:
                w.restore(st)
            except Exception:
                pass
        w.journal_write([])

    # ------------------------------------------------------------ 主循环
    def _tick(self):
        self._ticks += 1
        if self._closing:
            # 退出必须由跑消息循环的主线程完成：worker 线程里 PostQuitMessage
            # 只会给那个线程的队列发 WM_QUIT，主线程的 GetMessage 收不到，
            # 进程就退不掉。这里借定时器（主线程派发）把退出消息发进队列。
            try:
                w32ui.user32.PostQuitMessage(0)
            except Exception:
                pass
            return
        if self._pending_hotkey is not None:
            pending, self._pending_hotkey = self._pending_hotkey, None
            try:
                self.set_hotkey(pending)
            except Exception as exc:
                _log("hotkey update failed: %r" % (exc,))
        if self._pending_layout is not None:
            pending_layout, self._pending_layout = self._pending_layout, None
            try:
                self.set_layout(pending_layout)
            except Exception as exc:
                _log("layout update failed: %r" % (exc,))
        try:
            if not w.user32.IsWindow(self.dsh):
                self._reattach()
        except Exception:
            pass
        self._follow()
        self._flush_redraw()
        self._ensure_top()
        self._minimize_sync()
        self._prune()
        self._place_nub()
        self._edge_tick()
        self._check_pick()

    def _check_pick(self):
        """Close the add/remove panel on Esc or when it loses the foreground."""
        if not getattr(self, "_drop_on", False):
            return
        try:
            if time.monotonic() - getattr(self, "_drop_opened_at", 0.0) < 0.12:
                return
            if w.user32.GetAsyncKeyState(0x1B) & 0x8000:   # VK_ESCAPE
                self._close_drop()
                return
            if int(w.user32.GetForegroundWindow() or 0) != self._drop.hwnd:
                self._close_drop()
        except Exception:
            pass

    # ------------------------------------------------------------ 全局快捷键
    def _register_hotkey(self, spec: str) -> bool:
        if not spec or spec.strip().lower() in ("none", "off", "disabled"):
            _log("hotkey disabled")
            return False
        try:
            mods, vk = _parse_hotkey(spec)
            u = w.user32
            u.RegisterHotKey.argtypes = [wt.HWND, ctypes.c_int, wt.UINT, wt.UINT]
            u.RegisterHotKey.restype = wt.BOOL
            u.UnregisterHotKey.argtypes = [wt.HWND, ctypes.c_int]
            u.UnregisterHotKey.restype = wt.BOOL
            if not u.RegisterHotKey(self.root.hwnd, HOTKEY_ID, mods, vk):
                err = ctypes.get_last_error()
                _log("hotkey register failed %r: WinError %s %s"
                     % (spec, err, ctypes.FormatError(err) if err else ""))
                return False
            self._hotkey_spec = spec
            self._hotkey_ok = True
            _log("hotkey registered: %s" % spec)
            return True
        except Exception as exc:
            _log("hotkey disabled %r: %s" % (spec, exc))
            return False

    def _unregister_hotkey(self):
        if not getattr(self, "_hotkey_ok", False):
            return
        self._hotkey_ok = False
        try:
            w.user32.UnregisterHotKey(self.root.hwnd, HOTKEY_ID)
        except Exception:
            pass

    def _on_hotkey(self, hotkey_id, _lparam):
        if hotkey_id != HOTKEY_ID or not self._hotkey_ok:
            return
        try:
            self.cycle_next()
        except Exception as exc:
            _log("hotkey switch failed: %r" % (exc,))

    def set_hotkey(self, spec: str) -> bool:
        """运行中换快捷键；新键注册失败时尽量把旧键注册回来。"""
        if not spec or spec.strip().lower() in ("none", "off", "disabled"):
            self._unregister_hotkey()
            self._hotkey_spec = ""
            _log("hotkey disabled")
            return True
        old_spec, old_ok = self._hotkey_spec, self._hotkey_ok
        old_parsed = None
        if old_ok:
            try:
                old_parsed = _parse_hotkey(old_spec)
            except Exception:
                old_parsed = None
        self._unregister_hotkey()
        if self._register_hotkey(spec):
            return True
        if old_ok and old_parsed is not None:
            try:
                mods, vk = old_parsed
                if w.user32.RegisterHotKey(self.root.hwnd, HOTKEY_ID, mods, vk):
                    self._hotkey_spec = old_spec
                    self._hotkey_ok = True
                    _log("hotkey restored: %s" % old_spec)
            except Exception as exc:
                _log("hotkey restore failed: %r" % (exc,))
        return False

    def queue_hotkey(self, spec: str):
        """只由主线程调 RegisterHotKey；控制口的 worker 线程把请求排给 _tick。"""
        self._pending_hotkey = spec

    def queue_layout(self, layout: str):
        self._pending_layout = layout

    def set_layout(self, layout: str) -> bool:
        """切换旧版顶部浮条 / 侧栏 UI 布局（只影响原生标签条）。"""
        if layout not in ("sidebar", "floating"):
            _log("unknown layout: %r" % (layout,))
            return False
        if layout == self._layout:
            return True
        self._layout = layout
        self._nub_enabled = layout != "sidebar"
        self._edge_hide()
        try:
            self._close_drop()
            if self._nub_enabled:
                self._nub_sig = None
                self._nub.show(True)
                self._paint_nub(force=True)
                self._place_nub()
            else:
                self._nub.show(False)
        except Exception as exc:
            _log("layout switch failed: %r" % (exc,))
            return False
        _log("layout: %s" % layout)
        return True

    def cycle_next(self):
        """切到下一项：DSH → 第 1 个客户端 → … → 最后一个 → DSH。"""
        total = len(self.members) + 1
        target = (self.active + 1) % total
        if target == 0:
            # 循环回主窗口时如果是最小化状态，SetForegroundWindow 不保证还原
            try:
                if w.user32.IsIconic(self.dsh):
                    w.user32.ShowWindow(self.dsh, 9)
            except Exception:
                pass
        self.activate(target)

    # ------------------------------------------------------------ 边缘自动弹出
    def _icon_pixels(self, hwnd: int, size: int, bg):
        """取窗口/进程图标（已合成到给定底色），按 (hwnd, size, bg) 缓存。"""
        key = (int(hwnd), int(size), tuple(bg))
        cache = self._edge_icon_cache
        if key in cache:
            return cache[key]
        try:
            b64 = w.icon_ppm_b64(hwnd, size, bg=bg,
                                  exe_path=w.get_process_path(w.get_pid(hwnd)))
            if not b64:
                return None
            raw = base64.b64decode(b64)
            parts = raw.split(b"\n", 3)
            if len(parts) < 4 or parts[0] != b"P6":
                return None
            dims = parts[1].split()
            if len(dims) != 2 or int(dims[0]) != size or int(dims[1]) != size:
                return None
            px = parts[3]
            if len(px) != size * size * 3:
                return None
            cache[key] = px
            return px
        except Exception:
            return None

    def _edge_render(self):
        """用当前 hover 缩放/透明度重画 dock，并把窗口放到当前动画位置。"""
        if self._edge is None or self._edge_rect is None:
            return
        x, y, width, height = self._edge_rect
        self._edge.move(x + int(round(self._edge_slide)), y, width, height, show=False)
        layered.paint_dock(self._edge.hwnd, width, height, self._edge_count,
                           self._edge_active, self._edge_labels, self._edge_icons,
                           hotkey=self._hotkey_spec if self._hotkey_ok else "",
                           title="窗口切换", settings_label="快捷键设置",
                           scales=self._edge_scales,
                           footer_hover=self._edge_footer_hover,
                           opacity=self._edge_opacity,
                           hover=self._edge_hover,
                           scale=self._edge_ui_scale)

    def _edge_show(self, at_y: int):
        if self._layout != "sidebar":
            return
        g = self._geom()
        if not g:
            return
        scale = self._get_ui_scale()
        ox, oy, cw, ch = g
        tabs = self._tabs()
        hwnds = [self.dsh] + [m.hwnd for m in self.members]
        active = next((i for i, (_lab, act) in enumerate(tabs) if act), 0)
        max_tabs = 1
        while layered.drawer_height(max_tabs + 1, scale) <= ch - layered.ui_px(24, scale):
            max_tabs += 1
        offset = 0
        if len(tabs) > max_tabs:
            offset = max(0, min(active - max_tabs // 2, len(tabs) - max_tabs))
            tabs = tabs[offset:offset + max_tabs]
            hwnds = hwnds[offset:offset + max_tabs]
            active -= offset
        labels = [lab for lab, _act in tabs]
        width = layered.ui_px(EDGE_W, scale)
        height = layered.drawer_height(len(tabs), scale)
        edge_gap = layered.ui_px(4, scale)
        screen_gap = layered.ui_px(8, scale)
        x = ox + edge_gap
        y = max(oy + screen_gap, min(at_y - height // 2, oy + ch - height - screen_gap))
        icon_px = max(EDGE_ICON_PX, int(round(64 * scale)))
        icons = []
        for i, hwnd in enumerate(hwnds):
            bg = layered.DRAWER_ACTIVE_RGB if i == active else layered.DRAWER_IDLE_RGB
            icons.append((icon_px, icon_px,
                          self._icon_pixels(hwnd, icon_px, bg)))
        try:
            if self._edge is None:
                self._edge = w32ui.Wnd(topmost=True, layered=True, noactivate=False,
                                       show=False, on_press=self._edge_press)
            self._edge_active = active
            self._edge_labels = labels
            self._edge_icons = icons
            self._edge_rect = (x, y, width, height)
            self._edge_sig = tuple(labels) + (active, self._hotkey_spec if self._hotkey_ok else "")
            self._edge_geom = g
            self._edge_leave_at = 0.0
            self._edge_anchor_y = at_y
            self._edge_offset = offset
            self._edge_count = len(labels)
            self._edge_hits = layered.drawer_hits(width, height, len(labels), scale)
            self._edge_ui_scale = scale
            n_scale = len(labels) + 2
            self._edge_scales = [1.0] * n_scale
            self._edge_scale_from = [1.0] * n_scale
            self._edge_scale_to = [1.0] * n_scale
            self._edge_hover = -1
            self._edge_footer_hover = False
            self._edge_phase = "in"
            self._edge_anim_start = time.monotonic()
            self._edge_scale_at = [self._edge_anim_start] * n_scale
            self._edge_last_frame = self._edge_anim_start
            self._edge_opacity = 0.02
            self._edge_slide = -14.0 * scale
            self._edge_render()
            w.user32.ShowWindow(self._edge.hwnd, 4)   # SW_SHOWNOACTIVATE
            self._set_tick(16)
        except Exception as exc:
            _log("edge show failed: %r" % (exc,))
            self._edge_hide()

    def _edge_hide(self):
        if getattr(self, "_edge_phase", "hidden") == "hidden":
            return
        self._edge_phase = "hidden"
        self._edge_opacity = 1.0
        self._edge_slide = 0.0
        self._edge_hover = -1
        self._edge_footer_hover = False
        self._edge_leave_at = 0.0
        try:
            if self._edge is not None:
                self._edge.show(False)
        except Exception:
            pass

    def _edge_press(self, x: int, y: int):
        hits = self._edge_hits
        if self._edge_phase == "hidden" or not hits:
            return
        for i, (x0, y0, x1, y1) in enumerate(hits["tabs"]):
            cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
            half = (x1 - x0) / 2.0 * (self._edge_scales[i] if i < len(self._edge_scales) else 1.0)
            if abs(x - cx) <= half and abs(y - cy) <= half:
                target = self._edge_offset + i
                self._edge_hide()
                if 0 <= target <= len(self.members):
                    self.activate(target)
                return
        x0, y0, x1, y1 = hits["plus"]
        cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
        n = self._edge_count
        half = (x1 - x0) / 2.0 * (self._edge_scales[n] if n < len(self._edge_scales) else 1.0)
        if abs(x - cx) <= half and abs(y - cy) <= half:
            anchor = self._edge_rect
            self._edge_hide()
            self.open_picker(anchor=anchor)
            return
        x0, y0, x1, y1 = hits["footer"]
        cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
        fi = self._edge_count + 1
        half = (x1 - x0) / 2.0 * (self._edge_scales[fi] if fi < len(self._edge_scales) else 1.0)
        if abs(x - cx) <= half and abs(y - cy) <= half:
            self._edge_hide()
            self._settings_request_at = time.time()
            self.activate(0)

    def _edge_tick(self):
        """鼠标靠左边缘时展示图标 dock，并驱动弹出/收起与悬停放大动画。"""
        try:
            phase = self._edge_phase
            if self._layout != "sidebar":
                if phase != "hidden":
                    self._edge_hide()
                return
            if w.user32.IsIconic(self.dsh) or not w.user32.IsWindowVisible(self.dsh):
                if phase != "hidden":
                    self._edge_hide()
                return
            g = self._geom()
            if not g:
                if phase != "hidden":
                    self._edge_hide()
                return
            pt = wt.POINT()
            w.user32.GetCursorPos(ctypes.byref(pt))
            ox, oy, _cw, ch = g
            scale_now = self._get_ui_scale()
            hot_px = layered.ui_px(EDGE_HOT_PX, scale_now)
            in_hot = (ox <= pt.x <= ox + hot_px and oy <= pt.y <= oy + ch)
            now = time.monotonic()
            if phase == "hidden":
                if in_hot:
                    # 只有光标所在的最顶层窗口确实是 DSH 或某个已收编客户端才弹，
                    # 避免 DSH 被别的应用完全盖住时，在别的程序上误弹 topmost dock。
                    try:
                        under = w.user32.WindowFromPoint(w.POINT(pt.x, pt.y))
                        root = int(w.user32.GetAncestor(under, w.GA_ROOT) or 0) if under else 0
                    except Exception:
                        root = 0
                    allowed = {self.dsh} | {m.hwnd for m in self.members}
                    if root in allowed:
                        self._edge_show(pt.y)
                return

            # 切走 Alt+Tab 或焦点被其他程序拿走时，不把 topmost 浮窗留在别人上面
            fg = int(w.user32.GetForegroundWindow() or 0)
            if fg != self.dsh and fg not in {m.hwnd for m in self.members} and (
                    self._edge is None or fg != self._edge.hwnd):
                self._edge_hide()
                return

            if phase == "shown":
                tabs = self._tabs()
                labels = [lab for lab, _act in tabs]
                active = next((i for i, (_lab, act) in enumerate(tabs) if act), 0)
                sig = tuple(labels) + (active, self._hotkey_spec if self._hotkey_ok else "")
                if sig != self._edge_sig or g != self._edge_geom:
                    self._edge_show(self._edge_anchor_y)
                    return
                if abs(scale_now - self._edge_ui_scale) > 1e-3:
                    self._edge_show(pt.y)
                    return

            if phase == "in":
                t = (now - self._edge_anim_start) / EDGE_SHOW_SEC
                if t >= 1.0:
                    self._edge_phase = "shown"
                    self._edge_opacity = 1.0
                    self._edge_slide = 0.0
                    self._edge_last_frame = now
                    self._edge_render()
                else:
                    e = 1.0 - (1.0 - max(0.0, t)) ** 3
                    self._edge_opacity = max(0.02, e)
                    self._edge_slide = -14.0 * self._edge_ui_scale * (1.0 - e)
                    self._edge_render()
                self._set_tick(16)
                return

            if phase == "out":
                t = (now - self._edge_anim_start) / EDGE_HIDE_SEC
                if t >= 1.0:
                    self._edge_hide()
                    return
                e = 1.0 - max(0.0, t)
                self._edge_opacity = max(0.02, e * e)
                self._edge_slide = -10.0 * self._edge_ui_scale * (1.0 - e)
                self._edge_render()
                self._set_tick(16)
                return

            # phase == "shown"
            er = self._edge_rect
            in_box = (er is not None and er[0] <= pt.x < er[0] + er[2]
                      and er[1] <= pt.y < er[1] + er[3])
            if not in_box and not in_hot:
                if self._edge_leave_at <= 0.0:
                    self._edge_leave_at = now
                elif now - self._edge_leave_at >= EDGE_HIDE_DELAY:
                    self._edge_phase = "out"
                    self._edge_anim_start = now
                    self._edge_last_frame = now
                    self._edge_hover = -1
                    self._edge_footer_hover = False
                    self._edge_leave_at = 0.0
                    self._set_tick(16)
                    return
            else:
                self._edge_leave_at = 0.0

            hover = -1
            if in_box:
                lx, ly = pt.x - er[0], pt.y - er[1]
                for i, (x0, y0, x1, y1) in enumerate(self._edge_hits["tabs"]):
                    cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
                    sc = self._edge_scales[i] if i < len(self._edge_scales) else 1.0
                    half = (x1 - x0) / 2.0 * sc
                    if abs(lx - cx) <= half and abs(ly - cy) <= half:
                        hover = i
                        break
                if hover < 0:
                    x0, y0, x1, y1 = self._edge_hits["plus"]
                    n = self._edge_count
                    sc = self._edge_scales[n] if n < len(self._edge_scales) else 1.0
                    cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
                    half = (x1 - x0) / 2.0 * sc
                    if abs(lx - cx) <= half and abs(ly - cy) <= half:
                        hover = n
                if hover < 0:
                    x0, y0, x1, y1 = self._edge_hits["footer"]
                    n = self._edge_count + 1
                    sc = self._edge_scales[n] if n < len(self._edge_scales) else 1.0
                    cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
                    half = (x1 - x0) / 2.0 * sc
                    if abs(lx - cx) <= half and abs(ly - cy) <= half:
                        hover = n

            footer_hover = hover == self._edge_count + 1
            targets = [1.0] * (self._edge_count + 2)
            if 0 <= hover < len(targets):
                targets[hover] = EDGE_HOVER_SCALE

            changed = footer_hover != self._edge_footer_hover
            for i in range(len(self._edge_scales)):
                target = targets[i]
                if abs(target - self._edge_scale_to[i]) > 1e-9:
                    # Start from wherever the icon is right now: moving between
                    # neighbours is continuous, with no visual jump.
                    self._edge_scale_from[i] = self._edge_scales[i]
                    self._edge_scale_to[i] = target
                    self._edge_scale_at[i] = now
                t = min(1.0, max(0.0, now - self._edge_scale_at[i]) / EDGE_HOVER_SEC)
                eased = 1.0 - (1.0 - t) ** 3        # ease-out cubic
                new_scale = (self._edge_scale_from[i]
                             + (self._edge_scale_to[i] - self._edge_scale_from[i]) * eased)
                if t >= 1.0:
                    new_scale = self._edge_scale_to[i]
                if abs(new_scale - self._edge_scales[i]) > 1e-5:
                    self._edge_scales[i] = new_scale
                    changed = True
            self._edge_hover = hover
            self._edge_footer_hover = footer_hover
            if changed:
                self._edge_render()
            # Keep the 60Hz cadence while the dock is visible so hover input
            # is sampled promptly; it goes back to IDLE_MS when it hides.
            self._set_tick(16)
        except Exception:
            pass

    def _reattach(self):
        new = find_dsh_window(0)
        if not new or new == self.dsh:
            return
        self.dsh = new
        self._last_pos = (600, 300)
        self._last_client = None
        self._install_move_hook()
        try:
            w.set_owner(self._nub_hwnd, new)
        except Exception:
            pass
        self.activate(0)

    # ------------------------------------------------------------ 退出
    def quit(self):
        if self._closing:
            return
        self._closing = True
        self._edge_hide()
        self._unregister_hotkey()
        try:
            self.detach_all()
        finally:
            # 只销毁浮层；root（pump 窗口）必须保留到消息循环退出——
            # 它一毁，定时器消息就没人收，_tick 再也跑不到，WM_QUIT 发不出来，
            # 进程会挂在后台。真正的窗口清理由进程退出时由 OS 回收。
            for wnd in (getattr(self, "_drop", None), getattr(self, "_nub", None),
                        getattr(self, "_edge", None)):
                try:
                    wnd.destroy()
                except Exception:
                    pass
            # 立刻补一拍，让主线程尽快进入 _closing 分支投递 WM_QUIT。
            try:
                w.user32.PostMessageW(self._pump_hwnd, 0x0113, 0, 0)
            except Exception:
                pass

    # ------------------------------------------------------------ 控制端口
    def serve(self):
        host = self

        class Handler(socketserver.StreamRequestHandler):
            def handle(self):
                for raw in self.rfile:
                    line = raw.decode("utf-8", "replace").strip()
                    if not line:
                        continue
                    try:
                        req = json.loads(line)
                    except ValueError:
                        continue
                    cmd = req.get("cmd")
                    resp = {"ok": False}
                    try:
                        if cmd == "add":
                            hwnd = int(str(req.get("hwnd", "0")), 0)
                            resp = {"ok": host.adopt_window(hwnd)}
                        elif cmd == "list":
                            resp = {"ok": True, "active": host.active,
                                    "ticks": host._ticks, "tick_ms": host._tick_ms,
                                    "tabs": [lab for lab, _act in host._tabs()],
                                    "hwnds": [hex(m.hwnd) for m in host.members],
                                    "hotkey": host._hotkey_spec if host._hotkey_ok else None,
                                    "layout": host._layout,
                                    "settingsAt": round(host._settings_request_at, 3),
                                    "uiScale": round(host._get_ui_scale(), 3)}
                        elif cmd == "hotkey":
                            host.queue_hotkey(str(req.get("spec", "")))
                            resp = {"ok": True, "queued": True}
                        elif cmd == "layout":
                            host.queue_layout(str(req.get("layout", "")))
                            resp = {"ok": True, "queued": True}
                        elif cmd == "activate":
                            try:
                                idx = int(req.get("index", -1))
                            except (TypeError, ValueError):
                                idx = -1
                            if idx < 0 or idx > len(host.members):
                                resp = {"ok": False, "error": "index out of range"}
                            else:
                                host.activate(idx)
                                resp = {"ok": True, "active": host.active}
                        elif cmd == "candidates":
                            rows = []
                            for row in host._rows():
                                rows.append({
                                    "hwnd": int(row[0] or 0),
                                    "title": row[1] or "",
                                    "name": row[2] or "",
                                    "path": row[3] or "",
                                    "label": host._row_label(row),
                                })
                            resp = {"ok": True, "rows": rows}
                        elif cmd == "launch":
                            resp = {"ok": host.launch_candidate(
                                str(req.get("path") or ""),
                                str(req.get("name") or ""))}
                        elif cmd == "close":
                            try:
                                idx = int(req.get("index", 1))
                            except (TypeError, ValueError):
                                idx = 0
                            if idx < 1 or idx > len(host.members):
                                resp = {"ok": False, "error": "index out of range"}
                            else:
                                host.close_member(idx)
                                resp = {"ok": True}
                        elif cmd == "next":
                            host.cycle_next()
                            resp = {"ok": True}
                        elif cmd == "detach_all":
                            host.detach_all()
                            resp = {"ok": True}
                        elif cmd == "quit":
                            self.wfile.write((json.dumps({"ok": True}) + "\n").encode())
                            threading.Thread(target=host.quit, daemon=True).start()
                            return
                    except Exception as exc:
                        resp = {"ok": False, "error": str(exc)}
                    self.wfile.write((json.dumps(resp, ensure_ascii=False) + "\n").encode())

        socketserver.ThreadingTCPServer.allow_reuse_address = True
        srv = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler)
        port = srv.server_address[1]
        _save_json(CTRL_FILE, {"port": port, "pid": os.getpid(),
                               "dsh": self.dsh, "build": BUILD})
        threading.Thread(target=srv.serve_forever, daemon=False).start()
        return port



def ctrl_alive() -> int:
    info = _load_json(CTRL_FILE, {})
    port = int(info.get("port") or 0)
    old_pid = int(info.get("pid") or 0)
    if not port:
        return 0
    alive = False
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.4) as s:
            s.sendall(b'{"cmd":"list"}\n')
            alive = bool(s.makefile("rb").readline())
    except OSError:
        alive = False
    if not alive:
        return 0
    if info.get("build") != BUILD:
        try:
            k32 = ctypes.WinDLL("kernel32")
            k32.OpenProcess.restype = wt.HANDLE
            h = k32.OpenProcess(0x0001, False, old_pid)
            if h:
                k32.TerminateProcess(h, 0)
        except Exception:
            pass
        time.sleep(0.6)
        return 0
    return port


def main() -> int:
    args = sys.argv[1:]
    pid = 0
    adds = []
    hotkey = DEFAULT_HOTKEY
    hotkey_given = False
    layout = "floating"
    layout_given = False
    i = 0
    while i < len(args):
        arg = args[i]
        if arg == "--pid" and i + 1 < len(args):
            pid = int(args[i + 1]); i += 2
        elif arg == "--add" and i + 1 < len(args):
            adds.append(args[i + 1]); i += 2
        elif arg == "--hotkey":
            hotkey = args[i + 1] if i + 1 < len(args) else ""
            hotkey_given = True
            i += 2
        elif arg.startswith("--hotkey="):
            hotkey = arg.split("=", 1)[1]; i += 1
            hotkey_given = True
        elif arg == "--layout":
            layout = args[i + 1] if i + 1 < len(args) else ""
            layout_given = True
            i += 2
        elif arg.startswith("--layout="):
            layout = arg.split("=", 1)[1]; i += 1
            layout_given = True
        else:
            i += 1

    existing = ctrl_alive()
    if existing:
        try:
            with socket.create_connection(("127.0.0.1", existing), timeout=1.0) as s:
                reply = s.makefile("rb")
                if hotkey_given:
                    s.sendall(json.dumps({"cmd": "hotkey", "spec": hotkey}).encode() + b"\n")
                    print(reply.readline().decode(), flush=True)
                if layout_given:
                    s.sendall(json.dumps({"cmd": "layout", "layout": layout}).encode() + b"\n")
                    print(reply.readline().decode(), flush=True)
                for h in adds:
                    s.sendall(json.dumps({"cmd": "add", "hwnd": h}).encode() + b"\n")
                    print(reply.readline().decode(), flush=True)
        except OSError:
            pass
        if not adds and not hotkey_given and not layout_given:
            print(json.dumps({"port": existing, "reused": True}))
        return 0

    dsh = 0
    for _ in range(60):
        dsh = find_dsh_window(pid)
        if dsh:
            break
        time.sleep(0.5)
    if not dsh:
        print("等了 30 秒仍找不到 DeepSeek Harness 的主窗口", file=sys.stderr, flush=True)
        return 2

    host = DshHost(dsh, hotkey=hotkey, layout=layout)
    port = host.serve()
    print(json.dumps({"port": port, "dsh": hex(dsh)}), flush=True)
    for h in adds:
        try:
            host.adopt_window(int(h, 0))
        except ValueError:
            pass
    try:
        w32ui.run_loop()
    finally:
        try:
            host._unregister_hotkey()
        except Exception:
            pass
        if not host._closing:
            try:
                host.detach_all()
            except Exception:
                pass
        _save_json(CTRL_FILE, {})
    sys.stdout.flush()
    os._exit(0)


if __name__ == "__main__":
    sys.exit(main())
