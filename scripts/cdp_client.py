#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
cdp_client.py — 纯 Python 标准库实现的 Chrome/Edge 远程调试（CDP）客户端与专用浏览器启动器

特点：
- 不依赖 websocket-client、playwright、selenium 等第三方库（仅用 socket / hashlib / base64 / http.client / json / urllib）。
- 启动独立的阅卷专用浏览器，并默认带上禁止后台计时器降频的参数，减小化或切后台不会拖慢页面执行。
- 通过独立 user-data-dir 保留阅卷平台登录状态，与您日常上网的浏览器互不干扰。
"""
import base64
import hashlib
import http.client
import json
import os
import secrets
import socket
import struct
import subprocess
import sys
import time
import urllib.parse
import urllib.request


def http_json(port, path, method='GET', timeout=8):
    url = f'http://127.0.0.1:{port}{path}'
    req = urllib.request.Request(url, method=method, headers={'Host': f'127.0.0.1:{port}'})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode('utf-8')
    return json.loads(raw) if raw.strip() else {}


class WebSocket:
    """最小可用 RFC 6455 客户端（支持分片、ping/pong、大帧），用于本机 CDP 通信"""

    def __init__(self, ws_url, timeout=30):
        u = urllib.parse.urlparse(ws_url)
        self.host = u.hostname
        self.port = u.port or 80
        self.path = u.path + (('?' + u.query) if u.query else '')
        self.sock = socket.create_connection((self.host, self.port), timeout=timeout)
        self.sock.settimeout(timeout)
        self.buf = b''
        self._handshake()

    def _recv_more(self, n):
        while len(self.buf) < n:
            chunk = self.sock.recv(max(4096, n - len(self.buf)))
            if not chunk:
                raise ConnectionError('WebSocket 连接被关闭')
            self.buf += chunk

    def _read_exact(self, n):
        self._recv_more(n)
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def _handshake(self):
        key = base64.b64encode(secrets.token_bytes(16)).decode('ascii')
        req = (
            f'GET {self.path} HTTP/1.1\r\n'
            f'Host: {self.host}:{self.port}\r\n'
            'Upgrade: websocket\r\n'
            'Connection: Upgrade\r\n'
            f'Sec-WebSocket-Key: {key}\r\n'
            'Sec-WebSocket-Version: 13\r\n\r\n'
        )
        self.sock.sendall(req.encode('ascii'))
        hdr = b''
        while b'\r\n\r\n' not in hdr:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise ConnectionError('WebSocket 握手失败：连接关闭')
            hdr += chunk
            if len(hdr) > 65536:
                raise ConnectionError('WebSocket 握手响应异常')
        head, self.buf = hdr.split(b'\r\n\r\n', 1)
        first_line = head.split(b'\r\n', 1)[0].decode('latin1')
        if '101' not in first_line:
            raise ConnectionError('WebSocket 握手未返回 101: ' + first_line)

    def send_text(self, text):
        data = text.encode('utf-8')
        header = bytearray([0x81])
        n = len(data)
        if n < 126:
            header.append(0x80 | n)
        elif n <= 0xFFFF:
            header.append(0x80 | 126)
            header.extend(struct.pack('!H', n))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack('!Q', n))
        mask = secrets.token_bytes(4)
        header.extend(mask)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        self.sock.sendall(bytes(header) + masked)

    def _read_frame(self):
        b0, b1 = self._read_exact(2)
        fin = (b0 & 0x80) != 0
        opcode = b0 & 0x0F
        masked = (b1 & 0x80) != 0
        length = b1 & 0x7F
        if length == 126:
            length = struct.unpack('!H', self._read_exact(2))[0]
        elif length == 127:
            length = struct.unpack('!Q', self._read_exact(8))[0]
        mask = self._read_exact(4) if masked else None
        payload = self._read_exact(length)
        if mask:
            payload = bytes(c ^ mask[i % 4] for i, c in enumerate(payload))
        return fin, opcode, payload

    def recv_text(self, timeout=None):
        if timeout is not None:
            self.sock.settimeout(timeout)
        chunks = []
        while True:
            fin, opcode, payload = self._read_frame()
            if opcode == 0x8:
                raise ConnectionError('WebSocket 收到关闭帧')
            if opcode == 0x9:  # ping -> pong
                pong_hdr = bytearray([0x8A, 0x80 | len(payload)]) if len(payload) < 126 else None
                if pong_hdr is not None:
                    m = secrets.token_bytes(4)
                    mp = bytes(b ^ m[i % 4] for i, b in enumerate(payload))
                    self.sock.sendall(bytes(pong_hdr) + m + mp)
                continue
            if opcode == 0xA:
                continue
            chunks.append(payload)
            if fin:
                return b''.join(chunks).decode('utf-8')

    def close(self):
        try:
            self.sock.close()
        except Exception:
            pass


class CDPClient:
    def __init__(self, ws_url, timeout=40):
        self.ws = WebSocket(ws_url, timeout=timeout)
        self.next_id = 1
        self.timeout = timeout

    def call(self, method, params=None, timeout=None):
        mid = self.next_id
        self.next_id += 1
        msg = json.dumps({'id': mid, 'method': method, 'params': params or {}}, ensure_ascii=False)
        self.ws.send_text(msg)
        deadline = time.time() + (timeout or self.timeout)
        while True:
            remain = deadline - time.time()
            if remain <= 0:
                raise TimeoutError(f'CDP 调用超时: {method}')
            raw = self.ws.recv_text(timeout=max(1, remain))
            data = json.loads(raw)
            if data.get('id') != mid:
                continue  # 忽略推送事件
            if 'error' in data:
                raise RuntimeError(f"CDP {method} 报错: {json.dumps(data['error'], ensure_ascii=False)}")
            return data.get('result', {})

    def close(self):
        self.ws.close()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


def find_browser_exe(prefer='chrome'):
    candidates = []
    pf = os.environ.get('ProgramFiles', r'C:\Program Files')
    pf86 = os.environ.get('ProgramFiles(x86)', r'C:\Program Files (x86)')
    lad = os.environ.get('LOCALAPPDATA', '')
    if prefer == 'chrome':
        candidates += [
            os.path.join(pf, 'Google\\Chrome\\Application\\chrome.exe'),
            os.path.join(pf86, 'Google\\Chrome\\Application\\chrome.exe'),
            os.path.join(lad, 'Google\\Chrome\\Application\\chrome.exe'),
            os.path.join(pf, 'Microsoft\\Edge\\Application\\msedge.exe'),
            os.path.join(pf86, 'Microsoft\\Edge\\Application\\msedge.exe'),
        ]
    else:
        candidates += [
            os.path.join(pf86, 'Microsoft\\Edge\\Application\\msedge.exe'),
            os.path.join(pf, 'Microsoft\\Edge\\Application\\msedge.exe'),
            os.path.join(pf, 'Google\\Chrome\\Application\\chrome.exe'),
            os.path.join(pf86, 'Google\\Chrome\\Application\\chrome.exe'),
        ]
    for c in candidates:
        if c and os.path.exists(c):
            return c
    # Windows 注册表 App Paths 兜底
    if sys.platform == 'win32':
        import winreg
        names = ['chrome.exe', 'msedge.exe'] if prefer == 'chrome' else ['msedge.exe', 'chrome.exe']
        for name in names:
            for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
                try:
                    with winreg.OpenKey(hive, r'SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\\' + name) as k:
                        v, _ = winreg.QueryValueEx(k, '')
                        if v and os.path.exists(v):
                            return v
                except OSError:
                    pass
    raise FileNotFoundError('未找到 Chrome 或 Edge 浏览器可执行文件，请确认已安装 Chrome 或 Edge')


def is_debug_port_alive(port=9222):
    try:
        http_json(port, '/json/version', timeout=2)
        return True
    except Exception:
        return False


def list_pages(port=9222):
    arr = http_json(port, '/json/list', timeout=5)
    return [x for x in arr if x.get('type') == 'page']


def ensure_browser(port=9222, profile_dir=None, url='about:blank', prefer='chrome', extra_flags=None, reuse=True):
    """
    若本机已有开启指定调试端口的浏览器（且 reuse=True），直接复用；
    否则启动独立的阅卷专用浏览器（默认独立 profile 保留登录态，开启禁止后台降频参数）。
    返回 dict {launched: bool, pid: int|None, profileDir, exe}
    """
    if reuse and is_debug_port_alive(port):
        return {'launched': False, 'pid': None, 'reused': True, 'port': port}
    exe = find_browser_exe(prefer=prefer)
    if not profile_dir:
        profile_dir = os.path.join(os.path.expanduser('~'), '.fif-grading-browser-profile')
    os.makedirs(profile_dir, exist_ok=True)
    args = [
        exe,
        f'--remote-debugging-port={port}',
        f'--user-data-dir={profile_dir}',
        '--disable-background-timer-throttling',
        '--disable-renderer-backgrounding',
        '--disable-backgrounding-occluded-windows',
        '--no-first-run',
        '--no-default-browser-check',
        '--start-maximized',
    ]
    if extra_flags:
        args.extend(extra_flags)
    args.append(url)
    creationflags = 0
    if sys.platform == 'win32':
        creationflags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    proc = subprocess.Popen(args, creationflags=creationflags, close_fds=True)

    t0 = time.time()
    while time.time() - t0 < 35:
        if is_debug_port_alive(port):
            return {'launched': True, 'pid': proc.pid, 'reused': False, 'profileDir': profile_dir, 'exe': exe, 'port': port}
        time.sleep(0.4)
    raise RuntimeError(f'专用浏览器启动后 35 秒内未就绪（端口 {port}），可能被其他进程占用该端口')
