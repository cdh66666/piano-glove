#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""钢琴手套 · 本地串口桥（bridge）

为什么要有这么个东西
--------------------
调试台是个网页。网页想开串口只有一条路：Web Serial API。而这个 API：

  · 只有电脑版 Chrome / Edge 才有；
  · 要求安全上下文 —— 直接双击 .html 用 file:// 打开就是没有；
  · 侧边栏浏览器、内嵌 WebView、微信/豆包内置浏览器**一律没有**。

于是「点连接永远没反应」根本不是驱动问题，是那个浏览器压根没这个 API。

桥把串口搬到 Python 进程里：网页只跟 http://127.0.0.1:8123 说 HTTP，
由 Python 用 pyserial 去开真实串口。这样**任何能打开网页的东西**都能用，
而且不用选口 —— 桥自己扫描，仅对 10C4:EA60 CP210x 主控按 COM 数字顺序发 INFO 试探，
首个可打开的同类板就保持连接；INFO 只识别固件，不决定是否断开。

顺带还解决了两件事：
  1. 网页不用再弹「选择串口」对话框（Web Serial 每次都要弹，很烦）；
  2. 静态页和 API 同源，不用配 CORS。

用法
----
    python bridge.py                              # 起在 127.0.0.1:8123，自动找板子
    python bridge.py --port 8123
    python bridge.py --url COM4                   # 指定死某个口
    python bridge.py --url socket://127.0.0.1:9701   # 自测用（pyserial 的 URL 语法）
    python bridge.py --no-auto                    # 只提供 API，不自动连

HTTP API（页面同源直接 fetch，不需要 CORS 头）
    GET  /api/status                    桥/串口状态 + 端口清单 + 推荐理由
    POST /api/scan                      重新扫一遍串口，返回打分后的清单
    POST /api/connect   {port?, baud?}  不传 port 就自动挑推荐口
    POST /api/disconnect
    POST /api/send      {cmd, timeoutMs?, quietMs?, since?}
                        -> {pre, lines, first, ms, seq}
                        pre = 灌进来到命令发出前的杂线（比如 RATE_DONE 这类异步输出）
    POST /api/fire      {cmd} 或 {cmds:[…]}   只发不等（整曲演奏时用，不能被固件延迟卡住）
                        传 cmds 时**一次 write 全部写下去** —— 演奏时一帧几十条
                        MOVE，逐条 POST 会被浏览器同源连接数卡住，声音早就响了、
                        动作还在排队。
    GET  /api/lines?since=N&wait=S      长轮询拿异步输出行

安全
----
只 bind 127.0.0.1，并且校验 Origin：浏览器之外的页面（别的网站）发过来的
跨站请求一律 403。这不是防黑客，是防「随手打开的某个网页偷偷驱动你的手套」。
"""

from firmware_flash import FirmwareManager, exclusive
from usb_driver import get_driver_status
from usb_driver_install import USBDriverInstaller
from calibration_recordings import save_recording, read_recording

import argparse
import base64
import tempfile
import json
import math
import os
import re
import sys
import threading
import time
import traceback
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs, unquote
from urllib.request import urlopen

try:
    import serial
    import serial.tools.list_ports as list_ports
except ImportError:
    sys.stderr.write(
        "\n[!] 缺少 pyserial。装一下就好：\n"
        "    python -m pip install pyserial\n\n")
    raise

# ============================================================
# 推荐串口：按芯片打分
# ============================================================
# 微雪那块 ESP32 主控板板载的是 CP2102（Silicon Labs），所以它分最高。
# 其它芯片仅列出信息，不参与本项目自动或手动连接。
VENDOR_HINTS = [
    ("10C4", 100, "Silicon Labs CP210x —— 微雪 ESP32 主板板载的 USB 转串口"),
    ("1A86", 92, "沁恒 CH340 / CH9102 USB 转串口"),
    ("303A", 88, "乐鑫 ESP32-S3 原生 USB（芯片直出）"),
    ("0403", 84, "FTDI USB 转串口"),
    ("1A0C", 60, "其它乐鑫开发板"),
    ("2341", 55, "Arduino 官方板"),
]

# 这些口**永远不可能是**手套主板，探测它们纯属浪费时间：
#   蓝牙虚拟口、主板自带 ACPI 通信口、并口、软件虚拟口
BLACKLIST = [
    ("BTHENUM",  "蓝牙虚拟串口"),
    ("BTHMODEM", "蓝牙调制解调器"),
    ("LPTENUM",  "并口"),
    ("ROOT\\PORTS", "软件虚拟口"),
    ("ACPI\\PNP0501", "主板自带通信口（不是 USB 设备）"),
]
BLACKLIST_DESC = ["蓝牙", "Bluetooth", "红外", "IrDA"]

SCORE_PROBE_FLOOR = 0     # 分数 >= 这个值才值得去试探
SCORE_BLACKLISTED = -1000


def score_port(device, desc, hwid):
    """给一个串口打分，返回 (分数, 理由)。

    分数越高越可能是手套主板。被拉黑的返回 SCORE_BLACKLISTED。
    这是个**纯函数** —— 不碰硬件，所以可以拿假的 hwid 直接单测。
    """
    h = (hwid or "").upper()
    d = (desc or "")
    for frag, why in BLACKLIST:
        if frag.upper() in h:
            return SCORE_BLACKLISTED, "跳过：" + why
    for frag in BLACKLIST_DESC:
        if frag in d:
            return SCORE_BLACKLISTED, "跳过：描述里写着 " + frag
    for vid, sc, why in VENDOR_HINTS:
        if vid in h:
            return sc, why
    if "VID_" in h or "VID:" in h:
        return 20, "USB 串口设备（芯片没认出来，放最后试）"
    # 剩下的多半是板载口/虚拟口，还是试一下 —— 万一用户拿的就是它
    return 5, "非 USB 串口（最后才试）"


def cp210x_target(hwid):
    h = (hwid or '').upper()
    return bool(re.search(r'(?:VID:PID=10C4:EA60|VID_10C4&PID_EA60)', h))


def natural_port_key(entry):
    match = re.fullmatch(r'COM([0-9]+)', entry['device'], re.I)
    return (0, int(match.group(1))) if match else (1, entry['device'])


def rank_ports(entries=None):
    """列出并排序串口。entries=None 时去问操作系统要。

    entries 可以传 [(device, desc, hwid), ...]，方便单测。
    """
    if entries is None:
        entries = [(p.device, p.description or "", p.hwid or "") for p in list_ports.comports()]
    out = []
    for dev, desc, hwid in entries:
        sc, why = score_port(dev, desc, hwid)
        out.append({"device": dev, "desc": desc, "hwid": hwid,
                    "score": sc, "reason": why,
                    "candidate": cp210x_target(hwid), "eligible": cp210x_target(hwid)})
    out.sort(key=natural_port_key)
    return out


def short_reason(entry):
    return entry["reason"]


# ============================================================
# 串口会话
# ============================================================
PROBE_TTL = 20.0          # 探测结果缓存多久（秒）—— 免得每次重扫都把没回应的口又问一遍
LOG_MAX = 4000            # 保留多少行历史（够页面长轮询回补）


class Bridge(object):
    """一条串口 + 一个行缓冲日志。

    所有对外的读写都从这里过。线程模型：
      · 读线程     —— 唯一一个碰 ser.read 的人，读到的行塞进 self._log
      · 写锁       —— 保护 ser.write，避免两个请求把字节插花
      · 自动连接线程 —— 没连上时定期扫口、试探、连上
    """

    def __init__(self, url=None, baud=115200, auto=True):
        self._maintenance_lock = threading.RLock()
        self.firmware = FirmwareManager(self)
        self.url = url                 # 指定了口就一直用它
        self.recording_root = os.path.join(HOST_DIR, "calibration_recordings", re.sub(r"[^A-Za-z0-9_-]", "_", url)) if url else os.path.join(HOST_DIR, "calibration_recordings")
        self.baud = baud
        self.auto = auto and (url is None)
        self.ser = None
        self.port = None               # 当前实际连着的口（"COM4" 或 url）
        self.connected = False
        self.last_error = ""
        self.connected_at = 0.0
        self.reconnects = 0
        self.paused = False            # 用户按了「断开」就置位 —— 别立刻又给他连上
        self.firmware_recognized = None
        self.probe_ok = None           # 探测命中的那个口（给 UI 显示「推荐」）

        self._log = deque(maxlen=LOG_MAX)   # [(seq, line)]
        self._seq = 0
        self._log_base = 1                  # self._log[0] 对应的 seq
        self._cv = threading.Condition()
        self._wlock = threading.Lock()
        self._send_lock = threading.Lock()
        self._probe_cache = {}              # device -> (时间, 是否回应 INFO)
        self._stop = False
        self._reader = None

        self._reload_ports()

    # ---------- 端口清单 ----------
    def _reload_ports(self):
        try:
            self.ports = rank_ports()
        except Exception as e:                     # 枚举本身失败也不能把服务搞死
            self.ports = []
            self.last_error = "枚举串口失败：%s" % e

    # ---------- 日志 ----------
    def _push(self, line):
        with self._cv:
            self._seq += 1
            self._log.append((self._seq, line))
            self._log_base = self._log[0][0]
            self._cv.notify_all()

    def lines_since(self, since):
        """返回 seq > since 的所有行。"""
        with self._cv:
            if not self._log:
                return [], self._seq
            base = self._log[0][0]
            idx = max(0, since + 1 - base)
            return [{"seq": s, "line": l} for s, l in list(self._log)[idx:]], self._seq

    # ---------- 打开/关闭 ----------
    def _open_raw(self, target):
        """target 可以是 'COM4'，也可以是 pyserial 的 URL（socket://… / spy://…）。"""
        if "://" in target:
            ser = serial.serial_for_url(target, baudrate=self.baud, timeout=0.05,
                                        write_timeout=1.0, do_not_open=True)
            ser.open()
        else:
            # 默认打开方式会拉 DTR/RTS，手套主控立刻重启（手机热点跟着断）。先拉低再打开就不重启。
            ser = serial.Serial(None, self.baud, timeout=0.05, write_timeout=1.0)
            ser.port = target
            ser.dtr = False
            ser.rts = False
            ser.open()
        return ser

    def _start_reader(self):
        self._reader = threading.Thread(target=self._read_loop, name="pg-read", daemon=True)
        self._reader.start()

    def _read_loop(self):
        buf = b""
        ser = self.ser
        fails = 0
        while not self._stop:
            if ser is None or ser is not self.ser or not self.connected:
                return
            try:
                # Block only for the first byte; drain available bytes immediately.
                # read(4096) waited the full serial timeout on every short response.
                chunk = ser.read(max(1, min(4096, ser.in_waiting)))
            except Exception as e:
                # 主动 close() 时 ser 已经关了，这里必然会抛 —— 那是正常收工，不是掉线
                if not (self.connected and ser is self.ser):
                    return
                # 单次读异常不等于掉线。CP210x 在 USB 抖动、系统省电、或对端刚复位
                # 时会抛一次 SerialException，紧接着就恢复；以前这里立刻 _drop，
                # 页面看到的就是"点一下就断联"，然后要人去点「重新扫描并连接」。
                fails += 1
                if fails >= 5:
                    self._drop("串口读失败：" + str(e))
                    return
                time.sleep(0.12)
                continue
            if not chunk:
                # 长时间没有数据是正常的（空闲），不算失败；一旦读回来就清零。
                if fails:
                    fails = 0
                continue
            fails = 0
            buf += chunk
            while b"\n" in buf:
                raw, buf = buf.split(b"\n", 1)
                line = raw.decode("utf-8", "replace").rstrip("\r")
                if line.strip():
                    self._push(line)
        return

    def _drop(self, why):
        """断开（不关 ser，让 close 统一处理）。"""
        was = self.connected
        self.connected = False
        self.last_error = why
        if was:
            self._push("<<桥>> 串口断开：" + why)

    @exclusive
    def close(self):
        self.connected = False
        ser, self.ser = self.ser, None
        if ser is not None:
            try:
                ser.close()
            except Exception:
                pass
        reader = self._reader
        if reader and reader is not threading.current_thread():
            reader.join(timeout=2)
            if reader.is_alive():
                raise RuntimeError("串口读线程未退出，拒绝重新打开")
        self._reader = None
        self.port = None
        self.connected_at = 0.0        # 断了就别留着上次的时间戳，界面会照着它算「连了多久」
        with self._cv:
            self._cv.notify_all()

    @exclusive
    def select_port(self, target, baud=None):
        """Explicit user selection changes the reconnect target, never a movement goal."""
        if self.connected and self.port == target:
            self.paused = False
            return True, "已连接 " + target
        if self.connected:
            if not self._safe_confirmed():
                return False, "原设备停止未确认，未切换串口"
        self.paused = True
        self.close()
        self.url = target
        self.recording_root = os.path.join(HOST_DIR, "calibration_recordings", re.sub(r"[^A-Za-z0-9_-]", "_", target))
        ok, message = self.open(target, baud)
        self.paused = False  # Retry only this explicitly selected board after an open failure.
        return ok, message

    def _safe_confirmed(self, timeout=1.5):
        # A late tail of the previous reply can end send()'s quiet window before
        # OK SAFE arrives, so watch everything logged after the write instead.
        start = self._seq
        reply = self.send('SAFE', timeout_ms=int(timeout * 1000), quiet_ms=25)
        deadline = time.time() + timeout
        while True:
            lines = reply.get('lines', []) + [item['line'] for item in self.lines_since(start)[0]]
            if any(line.startswith('OK SAFE') and re.search(r'\barmed=0\b', line) for line in lines):
                return True
            if time.time() >= deadline or not self.connected:
                return False
            time.sleep(0.03)

    @exclusive
    def use_auto(self):
        """Drop an explicit port choice and go back to finding the CP210x board."""
        if self.connected:
            if not self._safe_confirmed():
                return False, "原设备停止未确认，未切换串口"
        self.paused = True
        self.close()
        self.url = None
        self.recording_root = os.path.join(HOST_DIR, "calibration_recordings")
        self.paused = False
        return self.autoconnect_once()

    @exclusive
    def open(self, target=None, baud=None):
        """连一个口。返回 (ok, 说明)。"""
        target = target or self.url or self.port
        if not target:
            return False, "没有指定串口"
        if self.url and target != self.url:
            return False, "本调试台固定连接 " + self.url
        if baud:
            self.baud = baud
        self.close()
        try:
            self.ser = self._open_raw(target)
        except Exception as e:
            code = getattr(e, "winerror", None)
            text = str(e)
            if code is None and ("PermissionError" in text or "拒绝访问" in text or "Access is denied" in text):
                code = 5  # pyserial 报这个错时不带 winerror
            hint = {5: "USB 口被卡住（别的程序占着，或软件被强关后驱动没放），拔插一下 USB 线",
                    31: "驱动栈卡住了，拔插一次 USB 基本就好"}.get(code, "")
            self.last_error = "打不开 %s：%s" % (target, e) + ("｜" + hint if hint else "")
            return False, self.last_error
        self.port = target
        self.connected = True
        self.connected_at = time.time()
        self.last_error = ""
        self.firmware_recognized = None
        # 立刻起读线程，不在这里做 reset_input_buffer()。
        # 曾经这里 sleep 0.25 秒再把缓冲里那点字节读出来当「上电主动上报」，
        # 结果 reset_input_buffer() 先把它清掉了 —— 板子上电自己吐的 BOOT 行
        # 直接消失（自测里那条 pre 断言就是这么照出来的）。
        # 读线程从第一毫秒就在听，什么都不会漏；这些行会先落到日志里，
        # 页面用 since 拿的时候会作为「杂线 pre」还给它，不会混进命令回复。
        self._start_reader()
        return True, "已连接 " + target

    # ---------- 探测 ----------
    @exclusive
    def probe(self, target, wait=1.6, use_cache=True):
        """给一个口发 INFO，看它回不回 OK INFO。会**真的开关串口**。

        返回 (是否命中, 说明)。绝不发任何驱动舵机的命令，插着什么都安全。

        注意：一般不用它做自动连接的判断（见 autoconnect_once —— 那才是主路径）。
        它留在这里是给手动排查用的：打开就复位、复位完又可能没启动完，
        所以这里要**多问几次**，一次不答不等于不是它。
        """
        now = time.time()
        if use_cache:
            hit = self._probe_cache.get(target)
            if hit and now - hit[0] < PROBE_TTL:
                return hit[1], hit[2]
        try:
            ser = self._open_raw(target)
        except Exception as e:
            self._probe_cache[target] = (now, False, "打不开：" + str(e))
            return False, self._probe_cache[target][2]
        try:
            time.sleep(0.35)                 # 让板子从"开串口导致的复位"里缓过来
            try:
                ser.reset_input_buffer()
            except Exception:
                pass
            buf = b""
            for _ in range(2):
                try:
                    ser.write(b"INFO\r\n")
                except Exception:
                    break
                t0 = time.time()
                while time.time() - t0 < wait / 2:
                    try:
                        d = ser.read(4096)
                    except Exception:
                        d = b""
                    if d:
                        buf += d
                        if b"OK INFO" in buf:
                            break
                    else:
                        time.sleep(0.02)
                if b"OK INFO" in buf:
                    break
            ok = b"OK INFO" in buf
            why = "回应了 OK INFO" if ok else ("收到 %d 字节但没 INFO" % len(buf) if buf else "没有任何回应")
            self._probe_cache[target] = (now, ok, why)
            return ok, why
        except Exception as e:
            self._probe_cache[target] = (now, False, "探测出错：" + str(e))
            return False, self._probe_cache[target][2]
        finally:
            try:
                ser.close()
            except Exception:
                pass

    def _wait_info(self, attempts=4, wait=0.7):
        """已经开着口了，问几次 INFO，看板子答不答。

        为什么不能只问一次：**打开串口本身会让 ESP32 复位**（CP2102 的 DTR/RTS
        接着自动复位电路）。刚 open 完就发 INFO，十有八九打在启动过程里，
        于是"板子明明插着、却判成不是它" —— 自动连接就成了随机事件。
        这里给足 4 × 0.7s，正常板子 1 秒内就答了。
        """
        start = self._seq
        for _ in range(attempts):
            if not self._write("INFO"):
                return False
            t0 = time.time()
            while time.time() - t0 < wait:
                lines, _ = self.lines_since(start)
                if any(l["line"].startswith("OK INFO") for l in lines):
                    return True
                time.sleep(0.04)
        return False

    # ---------- 自动连接 ----------
    @exclusive
    def autoconnect_once(self):
        """扫一遍，按推荐顺序逐个"开起来问一句"。返回 (ok, 说明)。

        为什么是"先开再问"而不是"先探再开"：
        探测和连接都要 open 一次串口，open 就复位。先探后连 = 复位两次，
        板子白等一轮启动；而且探测期间它还没启动完，很容易误判成"不是它"。
        所以直接开；INFO 仅用于识别固件，未识别仍保持串口，避免反复复位。
        """
        if self.connected:
            return True, "已连接 " + str(self.port)
        if self.paused:
            return False, "已被用户断开，等一个明确的连接请求"
        if self.url:
            return self.open(self.url)
        self._reload_ports()
        cands = [p for p in self.ports if p["candidate"]]
        if not cands:
            return False, "没有发现 10C4:EA60 CP210x 主控 —— 请检查 USB 数据线"
        # 自己再排一次，不指望调用方给的是排好的 —— "推荐口优先"是这一步的核心承诺，
        # 不能因为上游哪天忘了 sort 就悄悄退化成"按枚举顺序碰运气"。
        cands.sort(key=natural_port_key)
        tried = []
        for p in cands:
            dev = p["device"]
            hit = self._probe_cache.get(dev)
            if hit and not hit[1] and time.time() - hit[0] < PROBE_TTL:
                tried.append(dev + "(刚试过没回应)")
                continue
            ok, msg = self.open(dev)
            if not ok:
                self._probe_cache[dev] = (time.time(), False, "打不开")
                tried.append(dev + "(打不开)")
                continue
            if self._wait_info():
                self.firmware_recognized = True
                self._probe_cache[dev] = (time.time(), True, "OK INFO")
                self.probe_ok = dev
                self._push("<<桥>> 自动连接 " + dev + "（" + short_reason(p) + "）")
                return True, msg
            if self.connected and self.port == dev:
                self.firmware_recognized = False
                self.probe_ok = dev
                self._probe_cache[dev] = (time.time(), True, "串口已打开，固件未识别")
                self.last_error = "已连接 " + dev + "；固件未识别（无有效 OK INFO），串口保持连接"
                self._push("<<桥>> " + self.last_error)
                return True, self.last_error
            tried.append(dev + "(识别期间串口断开)")
        return False, "试过 " + " ".join(tried) + "，没有可保持连接的 CP210x 串口"

    def _autoloop(self):
        """没连上就一直扫。用户主动断开（paused）时不扫 —— 否则「断开」按钮会当场失效：
        前脚断开，后脚这一轮循环又给连回去了（自测里那条断言就是这么照出来的）。"""
        if self.url:
            while not self._stop:
                if not self.connected and not self.paused and not self.firmware.serialExclusive:
                    try:
                        self.open(self.url)
                    except RuntimeError:
                        pass  # Maintenance reserved the interface after the loop check.
                time.sleep(1.0)
            return
        if not self.auto:
            return
        while not self._stop:
            if not self.connected and not self.paused and not self.firmware.serialExclusive:
                try:
                    self.autoconnect_once()
                except Exception:
                    pass
                # 没连上就快扫（等热插拔），连上了就慢扫（只是看着）
                time.sleep(2.0)
            else:
                time.sleep(1.0)

    # ---------- 写 ----------
    @exclusive
    def _write(self, cmd):
        ser = self.ser
        if not self.connected or ser is None:
            self.last_error = "串口没连上"
            return False
        data = (cmd + "\r\n").encode("utf-8")
        try:
            with self._wlock:
                ser.write(data)
            return True
        except Exception as e:
            self._drop("写失败：" + str(e))
            return False

    @exclusive
    def fire(self, cmd):
        return self._write(cmd)

    @exclusive
    def fire_many(self, cmds):
        """把多条命令拼成**一个** buffer 写下去，返回实际写入的条数。

        为什么必须这么做：演奏时上位机一帧会产生几十条 MOVE。逐条 POST 的话，
        浏览器对同一 origin 的并发连接上限（6 条）会把请求排成长队，
        而声音是 Web Audio 当场同步出的 —— 早就响了，动作却要等几百毫秒才轮到
        串口。这就是用户报的「声音和动作不同步、延迟很严重」的根因。
        合成一次：N 个 HTTP 往返 → 1 个，串口也从 N 次 syscall → 1 次。

        注意这里**不做**逐条 flush，也不等任何回包 —— 演奏路径要的就是"甩出去"。
        """
        ser = self.ser
        if not self.connected or ser is None:
            self.last_error = "串口没连上"
            return 0
        lines = [str(c).strip() for c in cmds]
        lines = [c for c in lines if c]
        if not lines:
            return 0
        data = ("\r\n".join(lines) + "\r\n").encode("utf-8")
        try:
            with self._wlock:
                ser.write(data)
            return len(lines)
        except Exception as e:
            self._drop("写失败：" + str(e))
            return 0

    @exclusive
    def send(self, cmd, timeout_ms=2500, quiet_ms=140, since=None):
        """发一条命令并收回复。

        收尾规则和网页版一致：收到第一行后，安静 quiet_ms 毫秒就认为说完了，立刻返回。
        这样长得像 STATUS_ALL 的多行回复不会被死等到 timeout。
        """
        t0 = time.time()
        with self._send_lock:
            if not self.connected:
                return {"ok": False, "error": self.last_error or "串口没连上",
                        "pre": [], "lines": [], "first": None, "ms": 0,
                        "seq": self._seq}
            pre = []
            if since is not None:
                pre, _ = self.lines_since(since)
                pre = [p["line"] for p in pre]
            cur = self._seq
            if not self._write(cmd):
                return {"ok": False, "error": self.last_error,
                        "pre": pre, "lines": [], "first": None, "ms": 0, "seq": cur}
            got, first, last = [], None, t0
            deadline = t0 + timeout_ms / 1000.0
            idle_giveup = t0 + max(0.0, (timeout_ms - 200)) / 1000.0
            while True:
                fresh, _ = self.lines_since(cur)
                for item in fresh:
                    cur = item["seq"]
                    got.append(item["line"])
                    if first is None:
                        first = time.time()
                    last = time.time()
                now = time.time()
                # Explicit terminal replies avoid a quiet delay and incomplete multi-line scans.
                command_words = str(cmd).strip().upper().split()
                command_name = command_words[0] if command_words else ""
                terminal = None
                if command_name in ("INFO", "POSALL", "STATUS_ALL"):
                    terminal = "OK " + command_name
                elif command_name == "SCAN":
                    terminal = "SCAN_END"
                elif command_words[:2] == ["ARM", "CHECK"]:
                    terminal = "OK ARM CHECK"
                elif command_name == 'LIB' and len(command_words) > 1:
                    terminal = 'OK LIB ' + command_words[1]
                if terminal:
                    complete = any(line == terminal or line.startswith(terminal + " ") or
                                   line.startswith("ERR ") for line in got)
                else:
                    complete = bool(got) and (now - last) * 1000 >= quiet_ms
                if complete:
                    break
                if now >= deadline or (not got and now >= idle_giveup):
                    break
                with self._cv:
                    self._cv.wait(0.012)
            ms = (max(first or 0.0, last) - t0) * 1000.0
            return {"ok": True, "pre": pre, "lines": got,
                    "first": None if first is None else (first - t0) * 1000.0,
                    "ms": ms, "seq": cur}

    # ---------- 状态 ----------
    def status(self):
        return {
            "bridge": 1,
            "connected": self.connected,
            "port": self.port,
            "baud": self.baud,
            "auto": self.auto,
            "paused": self.paused,
            "fixed": self.url,
            "error": self.last_error,
            "recommended": self.probe_ok,
            "firmwareRecognized": self.firmware_recognized,
            "ports": [dict(p, selected=self.connected and p["device"] == self.port) for p in self.ports],
            "selected": self.port if self.connected else None,
            "seq": self._seq,
            "connectedAt": self.connected_at,
        }


# ============================================================
# HTTP 层
# ============================================================
HOST_DIR = os.path.dirname(os.path.abspath(__file__))
MIME = {".html": "text/html; charset=utf-8",
        ".js": "text/javascript; charset=utf-8",
        ".css": "text/css; charset=utf-8",
        ".json": "application/json; charset=utf-8",
        ".mid": "audio/midi",
        ".md": "text/markdown; charset=utf-8",
        ".png": "image/png",
        ".svg": "image/svg+xml",
        ".bat": "text/plain; charset=utf-8",
        ".py": "text/plain; charset=utf-8"}

# 这些路径不给静态服务 —— 免得随手一个 GET 就把主机上能开的串口列表/测试脚本全抖出去
DENY_PREFIX = ("/tests/shots",)
DENY_FILES = (".git",)


def peer_console_url(current_http_port, target):
    """Read-only lookup of the other local console; do not steal its serial handle."""
    for port in (8123, 8124):
        if port == current_http_port:
            continue
        try:
            with urlopen('http://127.0.0.1:%d/api/status' % port, timeout=.3) as response:
                state = json.load(response)
            if state.get('fixed') == target:
                return 'http://127.0.0.1:%d/web_piano_glove.html?simple=1' % port
        except Exception:
            continue
    return None


class SoftwareConsole:
    """USB adapter for the same curve-library endpoints served by the glove AP."""
    def __init__(self, bridge):
        self.bridge = bridge
        self.lock = threading.RLock()
        self.chunk_max = 96
        self.upload_session = None
        self.controller_id = None
        self.control_revision = 0
        from score_sources import ScoreSources
        self.sources = ScoreSources()
        # slot -> (connection, LIB_ITEM metadata, blob). LIB READ of a long score takes
        # seconds over serial; LIB LIST is ~0.4 s, so re-check the listing every time.
        self.score_cache = {}

    @staticmethod
    def fields(line):
        out = {}
        for key, value in re.findall(r'([a-z_]+)=([^ ]+)', line):
            if key not in ('hex', 'title_hex') and re.fullmatch(r'-?\d+', value): value = int(value)
            out[key] = value
        if 'title_hex' in out:
            out['title'] = bytes.fromhex(str(out.pop('title_hex'))).decode('utf-8')
        return out

    def command(self, cmd, timeout=3000):
        if self.bridge.firmware.serialExclusive:
            raise RuntimeError('正在烧录，请等待完成')
        r = self.bridge.send(cmd, timeout_ms=timeout, quiet_ms=25)
        lines = r.get('lines', [])
        errors = [line for line in lines if line.startswith('ERR ')]
        if not r.get('ok') or errors or not any(line.startswith('OK ' + cmd.split()[0] + ' ' + cmd.split()[1]) for line in lines):
            raise RuntimeError(errors[0] if errors else r.get('error') or '设备没有确认：' + cmd)
        return lines

    def library(self):
        with self.lock:
            info = self.command('LIB INFO')
            capacity = self.fields(next(line for line in info if line.startswith('OK LIB INFO')))
            announced = capacity.get('chunk_max')
            self.chunk_max = announced if type(announced) is int and 1 <= announced <= 384 else 96
            listing = self.command('LIB LIST', 6000)
        slots = [self.fields(line) for line in listing if line.startswith('LIB_ITEM ')]
        return {'ok': True, 'capacity': capacity, 'slots': slots}

    def status(self):
        result = self.bridge.status()
        result.update(upload_protocol='chunks-v1', upload_chunk_max=self.chunk_max,
                      upload_active=self.upload_session is not None, controller_id=self.controller_id or '')
        result.update(score_clock=None, calibration_advisory=None, play_from=False)
        if result.get('connected'):
            r = self.bridge.send('INFO', timeout_ms=3000, quiet_ms=25)
            result['device_info'] = ' '.join(r.get('lines', []))
            info = self.fields(result['device_info'])
            result.update(axes=info.get('axes'), first_id=info.get('first_id'))
            result['software_ready'] = (info.get('software_protocol') == 1 and info.get('axes') == 5 and info.get('first_id') == 1)
            result['calibration_ready'] = info.get('calibrated') == 1
            result['motion_busy'] = info.get('auto_active') == 1 or info.get('enroll_active') == 1
            result['enrollment_active'] = info.get('enroll_active') == 1
            result['motion_ready'] = bool(result['software_ready'] and result['calibration_ready'] and info.get('online') == 5
                                          and not result['motion_busy'] and self.upload_session is None)
            if result['software_ready'] and not result['enrollment_active']:
                library_info = self.command('LIB INFO')
                capabilities = self.fields(next(line for line in library_info if line.startswith('OK LIB INFO')))
                announced = capabilities.get('chunk_max')
                self.chunk_max = announced if type(announced) is int and 1 <= announced <= 384 else 96
                result['upload_chunk_max'] = self.chunk_max
                if capabilities.get('score_clock') == 'continuous-v1':
                    result['score_clock'] = 'continuous-v1'
                if capabilities.get('calibration_advisory') in (0, 1):
                    result['calibration_advisory'] = bool(capabilities['calibration_advisory'])
                result['play_from'] = capabilities.get('play_from') == 1
            elif result['software_ready']:
                # r29.3+ keeps score files readable while boot-time servo
                # discovery waits for motor power; older firmware rejects LIB.
                try:
                    library_info = self.command('LIB INFO')
                    capabilities = self.fields(next(line for line in library_info if line.startswith('OK LIB INFO')))
                    result['library_during_wait'] = capabilities.get('boot_wait_files') == 1
                except (RuntimeError, StopIteration):
                    result['library_during_wait'] = False
        else:
            result.update(software_ready=False, calibration_ready=False, motion_busy=False, motion_ready=False)
        return result

    def state(self):
        # KEEP and read-only STATE must remain available during a long transfer.
        revision = self.control_revision
        try:
            lines = self.command('LIB STATE')
        except RuntimeError as error:
            # This reply proves the USB transport is alive. Boot-time servo
            # discovery can persist while motor power is off; do not label it
            # a disconnected cable or pretend positions are available.
            if str(error) != 'ERR LIB enrollment_active':
                raise
            return dict(ok=True, active=False, device_ready=False,
                        connection_state='waiting_servos', connected=self.bridge.connected,
                        port=self.bridge.port, feedback=[], error='enrollment_active')
        for line in lines:
            if line.startswith('LIB_STATE '):
                value = json.loads(line[len('LIB_STATE '):])
                if not isinstance(value, dict): raise ValueError('设备状态格式不正确')
                result = dict(ok=True, **self.expand_state(value))
                break
        else:
            result = dict(ok=True, **self.fields(next(line for line in lines if line.startswith('OK LIB STATE'))))
        with self.lock:
            if revision == self.control_revision and (result.get('active') is False or result.get('active') == 0):
                self.controller_id = None
            result['controller_id'] = self.controller_id or ''
        return result

    def portal(self):
        lines = self.command('LIB PORTAL')
        for line in lines:
            if line.startswith('LIB_PORTAL '):
                value=json.loads(line[len('LIB_PORTAL '):])
                if not isinstance(value,dict):raise ValueError('热点诊断格式不正确')
                return dict(ok=True,**value)
        raise ValueError('未读到热点诊断')

    def release_usb(self):
        """Release PC control without cancelling the phone's independent run."""
        with self.lock:
            lines = self.command('LIB INFO')
            info = self.fields(next(line for line in lines if line.startswith('OK LIB INFO')))
            if info.get('release_usb') == 1:
                lines = self.command('LIB RELEASE')
                result = self.fields(next(line for line in lines if line.startswith('OK LIB RELEASE')))
                return {'ok': True, 'skipped': result.get('skipped') == 1, 'lines': lines}
            # Compatibility with earlier software firmware. The new command
            # closes the check/stop race; old firmware can only be checked.
            current = self.state()
            if (current.get('owner') == 'wifi' or
                    (current.get('active') and current.get('owner') != 'usb')):
                return {'ok': True, 'skipped': True, 'lines': []}
            lines = self.command('LIB STOP')
            reply = self.bridge.send('SAFE', timeout_ms=1000, quiet_ms=25)
            safe_lines = reply.get('lines', [])
            if not reply.get('ok') or any(line.startswith('ERR ') for line in safe_lines):
                raise RuntimeError('设备未确认电脑控制已释放')
            if not any(line.startswith('OK SAFE') for line in safe_lines):
                # The reply can land after send()'s quiet window; confirm from the log.
                confirm = getattr(self.bridge, '_safe_confirmed', None)
                if confirm is None or not confirm(1.0):
                    raise RuntimeError('设备未确认电脑控制已释放')
                safe_lines = safe_lines + ['OK SAFE']
            return {'ok': True, 'skipped': False, 'lines': lines + safe_lines}

    @staticmethod
    def expand_state(value):
        """Expand compact serial STATE v1 without changing the public HTTP schema.

        Ages are the firmware's actual per-register timestamps, never inferred
        from the host request time or filled with a false zero-age sample.
        """
        if 'v' not in value:
            return value
        if type(value.get('v')) is not int or value['v'] != 1:
            raise ValueError('设备状态协议版本不支持')
        def integer(key):
            result = value.get(key)
            if type(result) is not int:
                raise ValueError('设备状态字段不正确：' + key)
            return result
        def choice(key, choices):
            result = integer(key)
            if result not in choices:
                raise ValueError('设备状态字段超出范围：' + key)
            return choices[result]
        def text(key):
            result = value.get(key)
            if not isinstance(result, str):
                raise ValueError('设备状态文字字段不正确：' + key)
            return result
        scs = choice('p', {0: False, 1: True})
        result = {
            'active': choice('a', {0:False, 1:True}),
            'initializing': choice('i', {0:False, 1:True}),
            'mode': choice('m', {0:'score', 1:'train', 2:'pattern'}),
            'owner': choice('o', {0:'none', 1:'usb', 2:'wifi'}),
            'hold_variable': choice('r', {0:False, 1:True}),
            'test_mode': choice('x', {0:'NORMAL', 1:'OFFHAND'}),
            'model': 'SC09' if scs else 'STS3032-C001',
            'hold_adjustable': not scs,
            'piano_ids': [1,2,3,4,5], 'axes': 5, 'first_id': 1,
            'direction_source': 'fixed_model',
            'press_directions': ['min'] * 5,
            'error': text('e'), 'last_stop_reason': text('l'),
        }
        for compact, full in (
            ('s','slot'),('t','elapsed_ms'),('d','duration_ms'),('q','tempo'),
            ('k','mask'),('h','hold'),('z','recovery_mask'),('la','last_stop_at_ms'),
            ('pa','last_prepare_ms'),('pm','last_pose_ms'),('ts','device_ms'),('mm','moving_mask')):
            result[full] = integer(compact)
        encoder_range = value.get('er', 1023 if scs else 4095)
        if type(encoder_range) is not int or not 1 <= encoder_range <= 65535:
            raise ValueError('设备编码器范围不正确')
        result['encoder_range'] = encoder_range
        for compact, full, maximum in (('pt','pattern',2), ('ps','pattern_step',800), ('pc','pattern_total',800)):
            number = value.get(compact)
            if number is not None and (type(number) is not int or not 0 <= number <= maximum):
                raise ValueError('设备训练字段不正确：' + compact)
            result[full] = number
        fastest = value.get('pf')
        if fastest is not None and (type(fastest) is not int or fastest not in (0,1)):
            raise ValueError('设备最快训练状态不正确')
        result['fastest'] = None if fastest is None else bool(fastest)
        if result['pattern_step'] is not None and result['pattern_total'] is not None and result['pattern_step'] > result['pattern_total']:
            raise ValueError('设备训练步数超出总数')
        # These values belong to the device's virtual score clock. Old packets
        # do not claim that clock is running or that its next boundary is zero.
        result['clock_paused'] = choice('cp', {0:False,1:True}) if 'cp' in value else None
        result['score_clock'] = choice('ct', {0:None, 1:'continuous-v1'}) if 'ct' in value else None
        result['calibration_advisory'] = choice('ca', {0:False, 1:True}) if 'ca' in value else None
        if 'cl' in value:
            clock_limit = integer('cl')
            if not -1 <= clock_limit <= 86400000:
                raise ValueError('设备曲谱时钟边界不正确')
            result['clock_limit_ms'] = None if clock_limit == -1 else clock_limit
        else:
            result['clock_limit_ms'] = None
        for compact, full in (('si','score_index'), ('sn','score_total')):
            if compact in value:
                count = integer(compact)
                if not 0 <= count <= 60000:
                    raise ValueError('设备曲谱事件计数不正确：' + compact)
                result[full] = count
            else:
                result[full] = None
        if result['score_index'] is not None and result['score_total'] is not None and result['score_index'] > result['score_total']:
            raise ValueError('设备曲谱已提交事件数超出总数')
        bounds = value.get('b')
        if bounds is not None and (not isinstance(bounds, list) or len(bounds) != 5):
            raise ValueError('设备行程范围必须包含五台舵机')
        rows = value.get('f')
        valid_positions = value.get('pv')
        if valid_positions is not None and (type(valid_positions) is not int or not 0 <= valid_positions <= 31):
            raise ValueError('设备位置有效性掩码不正确')
        if not isinstance(rows, list) or len(rows) != 5:
            raise ValueError('设备反馈必须包含五台舵机')
        result['feedback'] = []
        for index, row in enumerate(rows):
            if not isinstance(row, list) or len(row) != 9 or any(type(x) is not int for x in row) or row[8] not in (0,1):
                raise ValueError('设备舵机反馈格式不正确')
            calibrated = minimum = maximum = allowed_minimum = allowed_maximum = None
            if bounds is not None:
                bound = bounds[index]
                if (not isinstance(bound, list) or len(bound) != 4 or any(type(x) is not int for x in bound)
                    or bound[3] not in (0,1) or not 0 <= bound[2] <= encoder_range
                    or not 0 <= bound[0] <= encoder_range or not 0 <= bound[1] <= encoder_range):
                    raise ValueError('设备舵机行程范围格式不正确')
                calibrated = bool(bound[3])
                if calibrated:
                    if bound[0] >= bound[1]:
                        raise ValueError('设备有效行程范围须按小到大')
                    minimum, maximum = bound[:2]
                    allowed_minimum = max(0, minimum - bound[2])
                    allowed_maximum = min(encoder_range, maximum + bound[2])
            result['feedback'].append(dict(
                id=index+1, position=row[0], target=row[1],
                min=minimum, max=maximum, allowed_min=allowed_minimum, allowed_max=allowed_maximum,
                calibration_valid=calibrated,
                sample_age_ms=row[2], position_age_ms=row[2], voltage_raw=row[3],
                temperature=row[4], current_raw=row[5], hold_limit=row[6],
                health_age_ms=row[7], health_valid=bool(row[8]),
                pos_valid=None if valid_positions is None else bool(valid_positions & (1 << index)),
                position_valid=None if valid_positions is None else bool(valid_positions & (1 << index)),
                position_sample_ms=(result['device_ms'] - row[2]) & 0xffffffff))
        return result

    def score(self, slot):
        slot = self.number(slot, 1, 100, '曲目位置')
        from score_codec import decode
        with self.lock:
            connection = (getattr(self.bridge, 'port', None), getattr(self.bridge, 'connected_at', None))
            listing = self.command('LIB LIST', 6000)
            meta = next((self.fields(line) for line in listing
                         if line.startswith('LIB_ITEM ') and self.fields(line).get('slot') == slot), None)
            cached = self.score_cache.get(slot)
            if meta is not None and cached is not None and cached[:2] == (connection, meta):
                blob = cached[2]
            else:
                lines = self.command('LIB READ %d' % slot, 15000)
                blob = bytes.fromhex(''.join(self.fields(line)['hex'] for line in lines if line.startswith('LIB_DATA ')))
                if meta is not None and len(blob) == meta.get('bytes'):
                    self.score_cache[slot] = (connection, meta, blob)
                else:
                    self.score_cache.pop(slot, None)
        return dict(ok=True, base64=base64.b64encode(blob).decode('ascii'),
                    source_preview=self.sources.lookup(blob), **decode(blob))

    @staticmethod
    def number(value, lo, hi, label):
        if isinstance(value, bool) or not re.fullmatch(r'\d+', str(value)) or not lo <= int(value) <= hi:
            raise ValueError(label + '超出范围')
        return int(value)

    @staticmethod
    def controller(value):
        if value is None or value == '':
            return ''
        if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', value):
            raise ValueError('controller_token_invalid')
        return value

    def _upload_owned(self, controller):
        session = self.upload_session
        if session is None:
            raise RuntimeError('upload_not_started')
        if session['controller'] != self.controller(controller):
            raise RuntimeError('controller_mismatch')
        if time.monotonic() - session['updated'] > 30:
            try:
                self.command('LIB ABORT')
            finally:
                self.upload_session = None
            raise RuntimeError('upload_timeout')
        return session

    def begin_upload(self, slot, size, controller=None):
        slot = self.number(slot, 1, 100, '曲目位置')
        size = self.number(size, 144, 960128, '曲谱大小')
        if (size - 128) % 16:
            raise ValueError('曲谱文件大小不正确')
        owner = self.controller(controller)
        with self.lock:
            if self.upload_session is not None:
                if time.monotonic() - self.upload_session['updated'] <= 30:
                    raise RuntimeError('upload_active_finish_or_abort_first')
                self.command('LIB ABORT')
                self.upload_session = None
            self.command('LIB BEGIN %d %d' % (slot, size))
            self.upload_session = dict(slot=slot, expected=size, data=bytearray(), controller=owner, updated=time.monotonic())
        return dict(ok=True, slot=slot, bytes=size, chunk_max=self.chunk_max)

    # 11-11 用户：换电脑播放提示“导入完整琴声”。完整琴声随曲子存进手套（固件 /sN.pga，LIB ABEGIN / AREAD）。
    def begin_audio(self, slot, size, controller=None):
        slot = self.number(slot, 1, 100, '曲目位置')
        size = self.number(size, 8, 131072, '琴声大小')
        owner = self.controller(controller)
        with self.lock:
            if self.upload_session is not None:
                if time.monotonic() - self.upload_session['updated'] <= 30:
                    raise RuntimeError('upload_active_finish_or_abort_first')
                self.command('LIB ABORT')
                self.upload_session = None
            self.command('LIB ABEGIN %d %d' % (slot, size))
            self.upload_session = dict(slot=slot, expected=size, data=bytearray(), controller=owner,
                                       updated=time.monotonic(), kind='audio')
        return dict(ok=True, slot=slot, bytes=size, chunk_max=self.chunk_max)

    def audio(self, slot):
        slot = self.number(slot, 1, 100, '曲目位置')
        with self.lock:
            lines = self.command('LIB AREAD %d' % slot, 15000)
        blob = bytes.fromhex(''.join(self.fields(line)['hex'] for line in lines if line.startswith('LIB_DATA ')))
        if not blob:
            raise RuntimeError('audio_missing')
        return dict(ok=True, base64=base64.b64encode(blob).decode('ascii'), bytes=len(blob))

    def upload_chunk(self, blob, controller=None):
        if not isinstance(blob, (bytes, bytearray)) or not 1 <= len(blob) <= self.chunk_max:
            raise ValueError('upload_chunk_size_invalid')
        with self.lock:
            session = self._upload_owned(controller)
            if len(session['data']) + len(blob) > session['expected']:
                raise ValueError('upload_chunk_exceeds_total')
            self.command('LIB CHUNK ' + blob.hex())
            session['data'].extend(blob)
            session['updated'] = time.monotonic()
            return dict(ok=True, received=len(session['data']), total=session['expected'])

    def commit_upload(self, controller=None):
        from score_codec import decode
        with self.lock:
            session = self._upload_owned(controller)
            if len(session['data']) != session['expected']:
                raise ValueError('upload_incomplete')
            if session.get('kind') == 'audio':
                try:
                    self.command('LIB COMMIT', 15000)
                finally:
                    self.upload_session = None
                return dict(ok=True, slot=session['slot'], bytes=session['expected'], kind='audio')
            try:
                score = decode(session['data'])
                self.score_cache.clear()
                self.command('LIB COMMIT', 15000)
            except Exception:
                try:
                    self.command('LIB ABORT')
                except Exception:
                    pass
                self.upload_session = None
                raise
            self.upload_session = None
            return dict(ok=True, slot=session['slot'], bytes=session['expected'], title=score['title'])

    def abort_upload(self, controller=None):
        with self.lock:
            if self.upload_session is None:
                return dict(ok=True)
            self._upload_owned(controller)
            self.command('LIB ABORT')
            self.upload_session = None
            return dict(ok=True)

    def upload(self, slot, blob, controller=None):
        from score_codec import decode
        slot = self.number(slot, 1, 100, '曲目位置')
        score = decode(blob)
        with self.lock:
            self.begin_upload(slot, len(blob), controller)
            try:
                for offset in range(0, len(blob), self.chunk_max):
                    self.upload_chunk(blob[offset:offset + self.chunk_max], controller)
                self.commit_upload(controller)
            except Exception:
                try: self.abort_upload(controller)
                except Exception: pass
                raise
        return {'ok': True, 'slot': slot, 'bytes': len(blob), 'title': score['title']}

    def action(self, action, b, controller=None):
        if action == 'play':
            cmd = 'LIB PLAY %d %d %d %d' % (self.number(b.get('slot'),1,100,'曲目位置'), self.number(b.get('tempo',100),50,1000,'速度'), self.number(b.get('amplitude',100),1,100,'幅度'), self.number(b.get('hold',100),0,100,'保持阻力'))
            start = self.number(b.get('from_ms', 0), 0, 86400000, '继续位置')
            if start:  # r29.5+: continue a paused score from this score time
                cmd += ' %d' % start
        elif action == 'train':
            cmd = 'LIB TRAIN %d %d %d' % (self.number(b.get('mask'),0,31,'手指组合'), self.number(b.get('hold',100),0,100,'保持阻力'), self.number(b.get('amplitude',100),1,100,'幅度'))
        elif action == 'pattern':
            rate = self.number(b.get('tempo',0),0,1000,'训练速度')
            if rate and rate < 50:
                raise ValueError('训练速度须为最快0或50至1000')
            cmd = 'LIB PATTERN %d %d %d %d %d' % (
                self.number(b.get('pattern'),0,2,'训练方式'), self.number(b.get('repeats',3),1,20,'重复次数'),
                rate, self.number(b.get('amplitude',100),1,100,'幅度'), self.number(b.get('hold',100),0,100,'保持阻力'))
        elif action == 'tempo': cmd = 'LIB TEMPO %d' % self.number(b.get('tempo'),50,1000,'速度')
        elif action == 'delete': cmd = 'LIB DELETE %d' % self.number(b.get('slot'),1,100,'曲目位置')
        elif action in ('stop','keep'): cmd = 'LIB ' + action.upper()
        else: raise ValueError('未知操作')
        owner = self.controller(controller)
        with self.lock:
            if action == 'stop' and b.get('scope') == 'owned':
                # Preparation, delayed errors and pagehide release only this
                # document's live USB run. A phone's independent run must not
                # be cancelled by the legacy global serial STOP command.
                current = self.state()
                if (self.controller_id != owner or not current.get('active') or
                        current.get('owner') != 'usb'):
                    return {'ok': True, 'skipped': True, 'lines': []}
                result = self.release_usb()
                self.control_revision += 1
                self.controller_id = None
                return result
            if self.controller_id is not None and self.controller_id != owner:
                # Re-read only when another tab claims an occupied session;
                # a completed device run must not leave a permanent UI lock.
                self.state()
                if self.controller_id is not None:
                    raise RuntimeError('controller_mismatch')
            # 11-11：上传中途没收尾时，这里以前会永远拒绝所有动作（只能重开软件）。超过 30 秒没动静就自动取消
            if self.upload_session is not None and action not in ('stop','keep') and time.monotonic() - self.upload_session['updated'] > 30:
                try:
                    self.command('LIB ABORT')
                except Exception:
                    pass
                self.upload_session = None
            if self.upload_session is not None and action not in ('stop','keep'):
                raise RuntimeError('upload_active_finish_or_abort_first')
            if action == 'delete':
                self.score_cache.clear()
            lines = self.command(cmd)
            if action in ('play','train','pattern'):
                self.control_revision += 1
                self.controller_id = owner
            elif action == 'stop':
                self.control_revision += 1
                self.controller_id = None
            return {'ok': True, 'lines': lines}

    def convert(self, b):
        from score_converter import recognize_pdf
        from conversion_progress import notify
        name = str(b.get('filename', ''))
        if not name.lower().endswith('.pdf'): raise ValueError('请选择PDF曲谱')
        data = base64.b64decode(b.get('base64',''), validate=True)
        if len(data) > 64 * 1024 * 1024 or not data.startswith(b'%PDF-'): raise ValueError('PDF文件不正确或超过64MB')
        bpm = self.number(b.get('bpm',120),10,240,'每分钟拍数')
        with tempfile.TemporaryDirectory(prefix='piano-score-') as root:
            path = os.path.join(root, os.path.basename(name))
            with open(path,'wb') as f: f.write(data)
            notify("loading",label="打开PDF")
            project = recognize_pdf(path, bpm=bpm)
            source_tempo = project.get('source_tempo_bpm')
            if (b.get('use_source_tempo',True) is True and type(source_tempo) in (int,float)
                    and math.isfinite(source_tempo) and 10<=source_tempo<=240):
                project['selection']['bpm']=source_tempo
            from score_automatic import prepare_automatic_project
            notify("arranging",label="整理右手演奏")
            prepare_automatic_project(project)
            from pdf_preview import render_pdf_pages
            notify("preview",label="生成原谱预览")
            project['page_previews'] = render_pdf_pages(path)
            if re.fullmatch(r'[0-9a-f]{64}', str(project.get('source_sha256', ''))):
                notify("saving",label="保存原谱定位")
                self.sources.record_document(project['source_sha256'], project['page_previews'], project.get('pages'))
        return {'ok': True, 'project': project}


def make_handler(bridge):
    software = SoftwareConsole(bridge)
    driver_installer = USBDriverInstaller()
    class Handler(BaseHTTPRequestHandler):
        server_version = "piano-glove-bridge"
        protocol_version = "HTTP/1.1"
        disable_nagle_algorithm = True  # Short feedback replies must not wait for delayed ACK.

        # ---- 小工具 ----
        def _origin_ok(self):
            """只放行同源和本机来源。

            别的网站如果让用户的浏览器去 POST /api/fire，是能真把舵机拧动的。
            所以这里按 Origin 拦一道 —— 没这个头（curl、同源 GET）就放过。

            "null" 也要放行：`file://` 打开的页面就是这个来源（直接双击 .html）。
            代价是沙箱 iframe 也能拿到 null —— 对这个本机调试台可以接受，
            真要不放心就把页面放到桥的地址上打开，别用 file://。
            """
            org = self.headers.get("Origin")
            if not org:
                return True
            if org == "null":
                return True
            try:
                host = urlparse(org).hostname
            except Exception:
                return False
            return host in ("127.0.0.1", "localhost", "[::1]", "::1")

        def _cors(self):
            """回跨来源头，让「不是桥托管的」页面也能跟桥说话。

            背景：页面原来用相对路径 /api/status，于是只有「从桥的地址打开」
            才找得到桥 —— 被别的本地服务器托管时它 404，直接双击 .html 时
            更离谱，相对路径被解析成 file:///C:/api/status。
            现在页面改成按候选清单朝 http://127.0.0.1:<port> 绝对地址问，
            所以桥必须回 CORS 头，否则浏览器把响应丢掉（页面照样报「桥没运行」）。

            只把这一个请求的 Origin 原样镜像回去（不是 `*`），而且**只在本机来源上才回** ——
            配合 _origin_ok 的白名单：外网站点仍旧 403，且连 CORS 头都拿不到，
            浏览器那边整条请求直接作废。
            """
            org = self.headers.get("Origin")
            if org and self._origin_ok():
                self.send_header("Access-Control-Allow-Origin", org)
                self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Piano-Controller")
            self.send_header("Access-Control-Max-Age", "600")

        def do_OPTIONS(self):
            """预检：页面 POST JSON 之前浏览器会先问一句，答不上就整条被拦。"""
            self.send_response(204 if self._origin_ok() else 403)
            self._cors()
            self.send_header("Content-Length", "0")
            self.end_headers()

        def _json(self, obj, code=200):
            body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self._cors()
            self.end_headers()
            self.wfile.write(body)

        def _body(self):
            n = int(self.headers.get("Content-Length") or 0)
            if not n:
                return {}
            try:
                return json.loads(self.rfile.read(n).decode("utf-8"))
            except Exception:
                return {}

        def log_message(self, fmt, *args):
            pass                                   # 别把访问日志刷满屏幕

        # ---- GET ----
        def do_GET(self):
            if not self._origin_ok():
                return self._json({"ok": False, "error": "跨站请求被拒绝"}, 403)
            u = urlparse(self.path)
            q = parse_qs(u.query)
            source_match = re.fullmatch(r'/api/software/source/([0-9a-f]{64})/(\d+)', u.path)
            if source_match:
                try:
                    body = software.sources.image(source_match[1], int(source_match[2]))
                    self.send_response(200)
                    self.send_header('Content-Type', 'image/png')
                    self.send_header('Content-Length', str(len(body)))
                    self.send_header('Cache-Control', 'private, max-age=3600')
                    self.end_headers()
                    return self.wfile.write(body)
                except (ValueError, FileNotFoundError):
                    return self._json({'ok':False, 'error':'原谱预览不存在'},404)
            if u.path == '/api/software/status':
                try: return self._json(software.status())
                except Exception as e: return self._json({'ok':False,'error':str(e)},409)
            if u.path == '/api/portal':
                try:return self._json(software.portal())
                except Exception as e:return self._json({'ok':False,'error':str(e)},409)
            if u.path == '/api/audio':
                try:
                    return self._json(software.audio((q.get('slot') or ['0'])[0]))
                except Exception as e:
                    return self._json({'ok': False, 'error': str(e)}, 409)
            if u.path in ('/api/library', '/api/state', '/api/score'):
                try:
                    result = software.library() if u.path == '/api/library' else software.score((q.get('slot') or ['0'])[0]) if u.path == '/api/score' else software.state()
                    return self._json(result)
                except Exception as e:
                    return self._json({'ok': False, 'error': str(e)}, 409)
            if u.path == "/api/calibration/recording":
                try:
                    return self._json(read_recording((q.get("id") or [""])[0], root=bridge.recording_root))
                except ValueError as e:
                    return self._json({"ok":False,"error":str(e)},400)
                except FileNotFoundError:
                    return self._json({"ok":False,"error":"轨迹记录不存在"},404)
            if u.path == "/api/firmware":
                return self._json(bridge.firmware.status())
            if u.path == "/api/driver":
                diagnostic = get_driver_status(list_ports.comports(), refresh=(q.get('refresh') or ['0'])[0] == '1')
                return self._json(dict(diagnostic, installation=driver_installer.status()))
            if u.path == "/api/status":
                return self._json(bridge.status())
            if u.path == "/api/ports":
                bridge._reload_ports()
                return self._json({"ports": bridge.ports})
            if u.path == "/api/lines":
                since = int((q.get("since") or ["0"])[0])
                wait = min(20.0, max(0.0, float((q.get("wait") or ["0"])[0])))
                lines, latest = bridge.lines_since(since)
                if not lines and wait > 0 and bridge.connected:
                    with bridge._cv:
                        bridge._cv.wait(wait)
                    lines, latest = bridge.lines_since(since)
                return self._json({"lines": lines, "seq": latest})
            return self._static(u.path)

        # ---- POST ----
        def do_POST(self):
            if not self._origin_ok():
                return self._json({"ok": False, "error": "跨站请求被拒绝"}, 403)
            u = urlparse(self.path)
            if u.path in ('/api/upload/begin', '/api/upload/chunk', '/api/upload/commit', '/api/upload/abort', '/api/audio/begin'):
                try:
                    size = int(self.headers.get('Content-Length') or 0)
                    if not 0 <= size <= (384 if u.path.endswith('/chunk') else 4096):
                        raise ValueError('upload_request_too_large')
                    raw = self.rfile.read(size)
                    body = {} if u.path.endswith('/chunk') else (json.loads(raw) if 'application/json' in (self.headers.get('Content-Type') or '') else {k:v[0] for k,v in parse_qs(raw.decode('utf-8')).items()})
                    controller = self.headers.get('X-Piano-Controller') or body.get('controller')
                    if u.path == '/api/audio/begin':
                        result = software.begin_audio(body.get('slot'), body.get('bytes'), controller)
                    elif u.path.endswith('/begin'):
                        result = software.begin_upload(body.get('slot'), body.get('bytes'), controller)
                    elif u.path.endswith('/chunk'):
                        result = software.upload_chunk(raw, controller)
                    elif u.path.endswith('/commit'):
                        result = software.commit_upload(controller)
                    else:
                        result = software.abort_upload(controller)
                    return self._json(result)
                except Exception as e:
                    return self._json({'ok':False,'error':str(e)},409)
            if u.path == '/api/upload':
                try:
                    n = int(self.headers.get('Content-Length') or 0)
                    if not 128 <= n <= 960128:
                        raise ValueError('曲谱文件大小不正确')
                    slot = int((parse_qs(u.query).get('slot') or ['0'])[0])
                    return self._json(software.upload(slot, self.rfile.read(n), self.headers.get('X-Piano-Controller')))
                except Exception as e:
                    return self._json({'ok': False, 'error': str(e)}, 400)
            if u.path in ('/api/play', '/api/train', '/api/pattern', '/api/tempo', '/api/stop', '/api/keep', '/api/delete'):
                try:
                    n = int(self.headers.get('Content-Length') or 0)
                    if n > 4096: raise ValueError('请求过大')
                    raw = self.rfile.read(n).decode('utf-8')
                    b = json.loads(raw) if 'application/json' in (self.headers.get('Content-Type') or '') else {k:v[0] for k,v in parse_qs(raw).items()}
                    return self._json(software.action(u.path.rsplit('/', 1)[1], b,
                        self.headers.get('X-Piano-Controller') or b.get('controller')))
                except Exception as e:
                    return self._json({'ok': False, 'error': str(e)}, 409)
            b = self._body()
            try:
                if u.path == '/api/software/convert':
                    try: return self._json(software.convert(b))
                    except (ValueError, TypeError) as e: return self._json({'ok':False,'error':str(e)},400)
                if u.path == '/api/software/check':
                    from score_automatic import check_project
                    try:return self._json(dict(ok=True,**check_project(b.get('project'))))
                    except (ValueError,TypeError,AttributeError) as e:return self._json({'ok':False,'error':str(e)},400)
                if u.path == '/api/software/export':
                    from score_converter import export_reviewed
                    from score_codec import encode
                    try:
                        project = b.get('project')
                        if isinstance(project,dict) and project.get('automatic_mode') is True:
                            from score_automatic import export_automatic
                            score = export_automatic(project,skip_pending=b.get('skip_pending',False))
                        else:
                            score = export_reviewed(project)
                            from score_performance import performance_notice, source_ids
                            from score_converter import export_scope
                            notice=performance_notice(export_scope(project)['notes'],source_ids(score),exported=True)
                            if notice:score['performance_notice']=notice
                        blob = encode(score)
                    except (ValueError, TypeError, AttributeError) as e: return self._json({'ok':False,'error':str(e)},400)
                    try:
                        associated = software.sources.associate(blob, b.get('project'), score)
                    except (ValueError, TypeError, OSError) as error:
                        return self._json({'ok':False,'error':str(error)},400)
                    result = {'ok': True, 'base64': base64.b64encode(blob).decode('ascii'), 'bytes': len(blob),
                              'source_preview_available':associated}
                    if score.get('partial_export'):
                        result.update(partial_export=score['partial_export'],
                                      skipped_pending_count=score['partial_export']['skipped_pending_count'])
                    if score.get('performance_notice'):
                        result['performance_notice']=score['performance_notice']
                    if score.get('performance') is not None:
                        performance = score['performance']
                        result.update(performance_summary={key:performance[key] for key in
                            ('version','mode','duration_ms','coverage','estimates','features','arrangement_id') if key in performance},
                            preferred_extension='pglpack', motion_only_pgl=True)
                    if associated:
                        try:
                            package = software.sources.package(blob)
                            if package is not None:
                                result.update(package_base64=base64.b64encode(package).decode('ascii'),
                                              package_extension='pglpack', package_bytes=len(package))
                        except (ValueError, OSError) as error:
                            # A valid compact score remains exportable if its
                            # optional preview bundle exceeds the phone limit.
                            result['package_error'] = str(error)
                    if score.get('performance') is not None and not result.get('package_base64'):
                        return self._json({'ok':False,'error':result.get('package_error') or
                            '练习编排需要随谱包保存完整琴声，当前未能生成，请检查或分段导出'},400)
                    return self._json(result)
                if u.path in ("/api/firmware/build", "/api/firmware/flash"):
                    origin = self.headers.get("Origin")
                    port = self.server.server_address[1]
                    if origin is not None and origin not in ("http://127.0.0.1:%s" % port, "http://localhost:%s" % port):
                        return self._json({"ok": False, "error": "固件维护仅接受本调试页面同源请求"}, 403)
                    try:
                        if u.path.endswith("/flash") and bridge.url and b.get("port") != bridge.url:
                            raise ValueError("本调试台固定连接 " + bridge.url)
                        return self._json(bridge.firmware.start(u.path.rsplit('/', 1)[1], b), 202)
                    except ValueError as e:
                        return self._json({"ok": False, "error": str(e)}, 400)
                    except RuntimeError as e:
                        return self._json({"ok": False, "error": str(e)}, 409)
                if u.path == "/api/calibration/recording":
                    try:
                        return self._json(save_recording(b, root=bridge.recording_root),201)
                    except ValueError as e:
                        return self._json({"ok":False,"error":str(e)},400)
                if bridge.firmware.serialExclusive:
                    return self._json({"ok": False, "error": "固件维护中：串口操作已锁定"}, 409)
                if u.path == "/api/driver/install":
                    if b:
                        return self._json({'ok':False, 'error':'驱动安装不接受自定义路径或下载地址'},400)
                    try:
                        return self._json(driver_installer.start(),202)
                    except (ValueError, RuntimeError) as error:
                        return self._json({'ok':False,'error':str(error)},409)
                if u.path == "/api/scan":
                    bridge._reload_ports()
                    ok, why = (None, "") if not b.get("probe") else bridge.autoconnect_once()
                    return self._json({"ok": True, "ports": bridge.ports,
                                       "connect": ({"ok": ok, "msg": why} if ok is not None else None)})
                if u.path == "/api/connect" and b.get("auto"):
                    bridge._reload_ports()
                    ok, msg = bridge.use_auto()
                    return self._json({"ok": ok, "msg": msg, "port": bridge.port, "ports": bridge.ports})
                if u.path == "/api/connect":
                    port = (b.get("port") or "").strip()
                    baud = b.get("baud")
                    explicit = bool(port)          # 调用方有没有点名要哪个口
                    port = port or bridge.url
                    if port and port != bridge.url:
                        peer_url = peer_console_url(self.server.server_port, port)
                        if peer_url:
                            return self._json({"ok":True,"redirect":peer_url,"msg":"该设备已在另一调试台打开"})
                    bridge.paused = False
                    if port:
                        bridge._reload_ports()
                        # Auto-connect only trusts the current CP210x board; an explicit choice may
                        # be another USB serial board (INFO still confirms the firmware).
                        known = any(p['device'] == port and (p.get('candidate') or p.get('score', 0) != SCORE_BLACKLISTED) for p in bridge.ports)
                        # 页面用 `{}` 表示"你自己挑"（web_piano_glove.html 有两处 bridgePost('/api/connect', {})）。
                        # 以前这里把空 body 兜底成 --url 的值，再拿它去枚举结果里比对：
                        # --url 是 socket://…（联调）或已经拔掉的旧口时必然对不上，
                        # 于是回 400「这个串口不是 USB 主控」—— 用户看到的是"连不上"，
                        # 实际只是没插线或口名过期。**没点名就不该按"点名"来判。**
                        if not known and explicit:
                            return self._json({'ok': False, 'error': '这个串口不是 USB 主控（蓝牙或主板自带串口），请换一个'}, 400)
                        if known:
                            ok, msg = bridge.select_port(port, baud)
                            if ok:
                                bridge.probe_ok = port
                        else:
                            ok, msg = bridge.autoconnect_once()
                    else:
                        ok, msg = bridge.autoconnect_once()
                    return self._json({"ok": ok, "msg": msg, "port": bridge.port,
                                       "baud": bridge.baud, "seq": bridge._seq,
                                       "ports": bridge.ports})
                if u.path == "/api/disconnect":
                    bridge.paused = True
                    bridge.close()
                    return self._json({"ok": True})
                if u.path == "/api/send":
                    r = bridge.send(str(b.get("cmd", "")),
                                    float(b.get("timeoutMs", 2500)),
                                    float(b.get("quietMs", 140)),
                                    b.get("since"))
                    return self._json(r)
                if u.path == "/api/fire":
                    cmds = b.get("cmds")
                    if cmds is None:
                        cmds = [b.get("cmd", "")]
                    if not isinstance(cmds, (list, tuple)):
                        cmds = [cmds]
                    n = bridge.fire_many(cmds)
                    return self._json({"ok": n > 0, "sent": n,
                                       "asked": len(cmds), "error": bridge.last_error})
            except Exception as e:
                return self._json({"ok": False, "error": str(e),
                                   "trace": traceback.format_exc()}, 500)
            return self._json({"ok": False, "error": "未知接口 " + u.path}, 404)

        # ---- 静态文件 ----
        def _static(self, path):
            if path == "/":
                path = "/web_piano_glove.html"
            path = unquote(path)
            if any(d in path for d in DENY_FILES) or path.startswith(DENY_PREFIX):
                return self._json({"ok": False, "error": "不给"}, 403)
            fp = os.path.normpath(os.path.join(HOST_DIR, path.lstrip("/\\")))
            if not fp.startswith(HOST_DIR):
                return self._json({"ok": False, "error": "越界"}, 403)
            if not os.path.isfile(fp):
                body = ("找不到 " + path).encode("utf-8")
                self.send_response(404)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                return self.wfile.write(body)
            size = os.path.getsize(fp)
            self.send_response(200)
            self.send_header("Content-Type", MIME.get(os.path.splitext(fp)[1].lower(),
                                                      "application/octet-stream"))
            self.send_header("Content-Length", str(size))
            self.send_header("Cache-Control", "no-store")   # 改完页面刷新就能看到
            self._cors()
            self.end_headers()
            with open(fp, "rb") as f:
                while True:
                    chunk = f.read(65536)
                    if not chunk:
                        break
                    try:
                        self.wfile.write(chunk)
                    except Exception:
                        return
            return

        def handle_one_request(self):
            # 浏览器长轮询会提前断连，这时 BaseHTTPRequestHandler 会喷一堆
            # ConnectionAbortedError 到 stderr。屏蔽掉，只当无事发生。
            try:
                BaseHTTPRequestHandler.handle_one_request(self)
            except (ConnectionResetError, ConnectionAbortedError, BrokenPipeError):
                self.close_connection = True

    return Handler


def main(argv=None):
    ap = argparse.ArgumentParser(description="钢琴手套本地串口桥")
    ap.add_argument("--port", type=int, default=int(os.environ.get("PG_BRIDGE_PORT", 8123)),
                    help="HTTP 端口（默认 8123）")
    ap.add_argument("--bind", default="127.0.0.1")
    ap.add_argument("--url", default=os.environ.get("PG_SERIAL_URL"),
                    help="写死串口，例如 COM4 或 socket://127.0.0.1:9701")
    ap.add_argument("--baud", type=int, default=115200)
    ap.add_argument("--no-auto", action="store_true", help="不自动扫描/连接")
    ap.add_argument("--open", action="store_true", help="起来后自动开浏览器")
    args = ap.parse_args(argv)

    bridge = Bridge(url=args.url, baud=args.baud, auto=not args.no_auto)
    threading.Thread(target=bridge._autoloop, name="pg-auto", daemon=True).start()

    srv = ThreadingHTTPServer((args.bind, args.port), make_handler(bridge))
    srv.daemon_threads = True
    url = "http://%s:%d/web_piano_glove.html?simple=1" % (args.bind, args.port)

    print("=" * 62)
    print(" 钢琴手套 · 本地串口桥")
    print("=" * 62)
    print(" 调试台： " + url)
    if args.url:
        print(" 串口：   %s（写死，%d baud）" % (args.url, args.baud))
    elif args.no_auto:
        print(" 串口：   不自动连接（页面上手动选）")
    else:
        print(" 串口：   自动扫描 + 自动连接（拔了再插会自己连回来）")
    ports = bridge.ports
    if ports:
        for p in ports:
            mark = "★推荐" if p["candidate"] else " 跳过"
            print("   %s %-6s %s  —— %s" % (mark, p["device"], p["desc"][:36], p["reason"]))
    else:
        print("   （现在一个串口都没发现）")
    print("-" * 62)
    print(" 页面里不用再选串口。改完页面文件刷新即可（不缓存）。")
    print(" Ctrl+C 退出。")
    print("=" * 62)
    sys.stdout.flush()

    if args.open:
        import webbrowser
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n[*] 收工")
    finally:
        bridge.close()


if __name__ == "__main__":
    main()
