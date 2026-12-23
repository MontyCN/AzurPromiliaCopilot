"""
Native Bilibili Cloud Gaming protocol client and APC Device driver.

Implements Bilibili Cloud Game v2 (`line3-h5-mobile-api.biligame.com/api/cloud_game/`)
paired with Haima Cloud HMCP SaaS (`saas-rel.haimawan.com/s/rest/api`, Access WS,
RTMP H.264 video stream via OpenCV/FFmpeg, and Instance Input WS for multi-touch/IME/keys).

Requires zero Android device, zero emulator, and zero browser. Users authenticate their own
Bilibili account via official Bilibili App QR code scan (`passport-tv-login`), and tokens are
persisted locally under `config/cloud_profile/<config_name>/bili_token.json` (gitignored).
"""
import atexit
import base64
import collections
import hashlib
import io
import json
import os
import random
import select
import socket
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

import cv2
import numpy as np
import wsproto
import wsproto.connection
import wsproto.events
from alasio.base.op.rng import random_rectangle_point
from alasio.base.timer import Timer
from alasio.device.base import DeviceBase
from alasio.ext.cache import cached_property
from alasio.logger import logger
from Crypto.Cipher import AES
from Crypto.Util.Padding import pad, unpad
from PIL import Image, ImageDraw, ImageFont

from module.base.button import get_button
from module.device.browser import (
    cloud_profile_dir,
    write_session_meta,
)
from module.device.cloud_patch import mask_uid
from module.device.control import TouchBuilder, drag_wait, ensure_int, ensure_time, insert_swipe, point2str
from module.device.device import StuckAndClickMixin
from module.device.screenshot import SCREEN_SIZE, limit_in
from module.exception import GameNotRunningError, NeedPlayerError, RequestHumanTakeover, session_terminated

# ---------------------------------------------------------------------------
# Protocol constants (from Bilibili Android client & Haima HMCP SaaS SDK)
# ---------------------------------------------------------------------------

BILI_TOKEN_FILE = 'bili_token.json'
BILI_GAME_BASE_ID = 111392
BILI_FOREIGN_GAME_ID = 'com.manjuu.promilia.bilibili'
BILI_CHANNEL_ID = 'bili'
BILI_CONFIG_INFO = 'BILIGAMECENTER'

# Standard Bilibili Android client appkey/appsec for passport-tv-login & app API signing
BILI_APPKEY = '783bbb7264451d82'
BILI_APPSEC = '2653583c8873dea268ab9386918b1d65'

BILI_PASSPORT_QR_AUTH = 'https://passport.bilibili.com/x/passport-tv-login/qrcode/auth_code'
BILI_PASSPORT_QR_POLL = 'https://passport.bilibili.com/x/passport-tv-login/qrcode/poll'
BILI_CLOUD_API_BASE = 'https://line3-h5-mobile-api.biligame.com/api/cloud_game/'
BILI_USER_AGENT = (
    'Mozilla/5.0 BiliDroid/8.35.0 (bbcallen@gmail.com) '
    'os/android mobi_app/android build/8350300 channel/bili'
)

# Bilibili GameAESUtil parameters for decrypting `credentials.access_sec_key`
BILI_SECRET_AES_KEY = b'EXBWRP8TVtLh8CheF5myxA=='
BILI_SECRET_AES_IV = b'16-Bytes--String'
BILI_SECRET_KV_ID = '1'
# Bilibili Cloud Game SDK (`HmyLandActivity`) RSA public key for `init` -> `rsa_key` handshake
BILI_CLOUD_RSA_PUBKEY = (
    'MIGfMA0GCSqGSIb3DQEBAQUAA4GNADCBiQKBgQDqEKWMNnzMHOPDbslsHlRmC1VFKk3UKohPh18v9bQ4'
    'lsGCFQ2YGgO40B/RvyNkopLNocgwIKSGQn0gdFkgBigAtNWrGv2qkfrD/JS3RciAha52u1op7qrkMyzXU'
    'RMni4LEQLCHVhSl2gtIGpxDJClyXopoKYamqL4udX+QHLhPoQIDAQAB'
)

# Haima HMCP SaaS control plane
HAIMA_SAAS_URL = 'https://saas-rel.haimawan.com/s/rest/api'
HAIMA_AES_PREFIX = 'and0123456789012'
HAIMA_PROTOCOL_VERSION = '3.0.10'
HAIMA_SDK_VERSION = 'master-PRJ-12052-04c36c46'
HAIMA_CLI_PARAM = f's_{HAIMA_SDK_VERSION}'
HAIMA_CLIENT_PKG = 'tv.danmaku.bili'

# Haima action IDs
HAIMA_ACT_GET_DEVICE_ID = 104
HAIMA_ACT_GET_CONFIGURE = 108
HAIMA_ACT_STOP_SERVICE = 202
HAIMA_ACT_GET_CLOUD_SERVICE_V2 = 211

# Haima Access WS message envelope types (`com.haima.hmcp.beans.Message`)
HAIMA_MSG_TYPE_PAY = 1
HAIMA_MSG_TYPE_SYSTEM = 2

# Haima Access WS operation codes
HAIMA_OP_QUEUE = 1
HAIMA_OP_ERROR = 3
HAIMA_OP_STREAM_URL = 5
HAIMA_OP_GAME_OVER = 6
HAIMA_OP_STREAM_URL_ALT = 14
HAIMA_OP_PAUSE_SOON = 18
HAIMA_OP_PAUSED = 19
HAIMA_OP_NO_INPUT_TIMEOUT = 25
HAIMA_OP_PLAYING_TIME = 37

# Haima PASS keycodes (KeyMapUtil.KeyMap_androidKeyCode2PASSKey)
HAIMA_KEY_BACKSPACE = 8
HAIMA_KEY_ENTER = 13
HAIMA_KEY_BACK = 158  # Android KEYCODE_BACK (4) -> 0x9e

MIN_CLOUD_VIDEO_SIZE = (320, 180)
QUEUE_WAIT_TIMEOUT = 900.0
STREAM_WARMUP_TIMEOUT = 25.0
CLOUD_SSO_MAX_ATTEMPTS = 25
CLOUD_SSO_INIT_TIMEOUT = 2.0
CLOUD_SSO_SINGLE_BIND_TIMEOUT = 3.0
CLOUD_SSO_NO_BIND_TIMEOUT = 35.0
CLOUD_SSO_TOTAL_TIMEOUT = 45.0
HAIMA_ARCHIVE_RETRY_INTERVAL = 3.0
HAIMA_ARCHIVE_MAX_RETRIES = 10


# ---------------------------------------------------------------------------
# Pure-Python ISO 18004 QR Code encoder (Byte mode, EC level L, Versions 1-10)
# Zero external QR library required; renders crisply for Web UI & CLI login.
# ---------------------------------------------------------------------------

_QR_GF_EXP = [0] * 512
_QR_GF_LOG = [0] * 256
_x = 1
for _i in range(255):
    _QR_GF_EXP[_i] = _x
    _QR_GF_LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _QR_GF_EXP[_i] = _QR_GF_EXP[_i - 255]

# (version, total_data_codewords, ec_per_block, num_blocks_g1, data_per_g1, num_blocks_g2, data_per_g2, align_coords)
# EC level L, versions 1..10 (up to 271 bytes in Byte mode)
_QR_VERSION_SPECS = [
    (1, 19, 7, 1, 19, 0, 0, ()),
    (2, 34, 10, 1, 34, 0, 0, (6, 18)),
    (3, 55, 15, 1, 55, 0, 0, (6, 22)),
    (4, 80, 20, 1, 80, 0, 0, (6, 26)),
    (5, 108, 26, 1, 108, 0, 0, (6, 30)),
    (6, 136, 18, 2, 68, 0, 0, (6, 34)),
    (7, 156, 20, 2, 78, 0, 0, (6, 22, 38)),
    (8, 194, 24, 2, 97, 0, 0, (6, 24, 42)),
    (9, 232, 30, 2, 116, 0, 0, (6, 26, 46)),
    (10, 274, 18, 2, 68, 2, 69, (6, 28, 50)),
]

# Precomputed 18-bit version info for versions 7..10 (BCH(18, 6))
_QR_VERSION_INFO = {
    7: 0x07C94,
    8: 0x085BC,
    9: 0x09A99,
    10: 0x0A4D3,
}


def _gf_mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _QR_GF_EXP[_QR_GF_LOG[a] + _QR_GF_LOG[b]]


def _rs_generator(degree: int) -> list[int]:
    poly = [1]
    for i in range(degree):
        nxt = [0] * (len(poly) + 1)
        root = _QR_GF_EXP[i]
        for j, coef in enumerate(poly):
            nxt[j] ^= coef
            nxt[j + 1] ^= _gf_mul(coef, root)
        poly = nxt
    return poly


def _rs_encode(data: list[int], ec_len: int) -> list[int]:
    gen = _rs_generator(ec_len)
    rem = [0] * ec_len
    for byte in data:
        factor = byte ^ rem[0]
        rem = rem[1:] + [0]
        if factor != 0:
            for j in range(ec_len):
                rem[j] ^= _gf_mul(gen[j + 1], factor)
    return rem


def _qr_format_bits(ec_bits: int, mask: int) -> int:
    data = (ec_bits << 3) | mask
    rem = data
    for _ in range(10):
        rem = (rem << 1) ^ ((rem >> 9) * 0x537)
    return ((data << 10) | rem) ^ 0x5412


def encode_qr_matrix(text: str) -> list[list[bool]]:
    """
    Encode UTF-8 text into a standards-compliant ISO 18004 QR boolean matrix (EC level L).
    """
    raw = text.encode('utf-8')
    spec = None
    for s in _QR_VERSION_SPECS:
        ver, total_dc = s[0], s[1]
        count_bits = 8 if ver <= 9 else 16
        cap_bits = total_dc * 8
        if 4 + count_bits + len(raw) * 8 <= cap_bits:
            spec = s
            break
    if spec is None:
        raise ValueError(f'QR payload too long ({len(raw)} bytes, max 271)')

    ver, total_dc, ec_len, g1_cnt, g1_dc, g2_cnt, g2_dc, align = spec
    size = 17 + ver * 4

    # 1. Bit stream (Byte mode = 0100)
    bits: list[int] = []

    def push(val: int, length: int) -> None:
        for shift in range(length - 1, -1, -1):
            bits.append((val >> shift) & 1)

    push(0b0100, 4)
    push(len(raw), 8 if ver <= 9 else 16)
    for b in raw:
        push(b, 8)
    cap_bits = total_dc * 8
    push(0, min(4, cap_bits - len(bits)))
    while len(bits) % 8 != 0:
        bits.append(0)
    codewords = []
    for i in range(0, len(bits), 8):
        v = 0
        for b in bits[i:i + 8]:
            v = (v << 1) | b
        codewords.append(v)
    pad_bytes = (0xEC, 0x11)
    pidx = 0
    while len(codewords) < total_dc:
        codewords.append(pad_bytes[pidx & 1])
        pidx += 1

    # 2. Split into blocks and compute Reed-Solomon EC
    blocks: list[list[int]] = []
    ecs: list[list[int]] = []
    pos = 0
    for _ in range(g1_cnt):
        blk = codewords[pos:pos + g1_dc]
        pos += g1_dc
        blocks.append(blk)
        ecs.append(_rs_encode(blk, ec_len))
    for _ in range(g2_cnt):
        blk = codewords[pos:pos + g2_dc]
        pos += g2_dc
        blocks.append(blk)
        ecs.append(_rs_encode(blk, ec_len))

    # Interleave data then EC codewords
    stream: list[int] = []
    max_dc = max(len(b) for b in blocks)
    for i in range(max_dc):
        for blk in blocks:
            if i < len(blk):
                stream.append(blk[i])
    for i in range(ec_len):
        for ec in ecs:
            stream.append(ec[i])

    # 3. Build module grid & function mask
    grid = [[False] * size for _ in range(size)]
    func = [[False] * size for _ in range(size)]

    def set_fn(r: int, c: int, val: bool) -> None:
        grid[r][c] = val
        func[r][c] = True

    # Finder patterns + separators
    for fr, fc in ((0, 0), (0, size - 7), (size - 7, 0)):
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                r, c = fr + dr, fc + dc
                if 0 <= r < size and 0 <= c < size:
                    in_outer = 0 <= dr <= 6 and 0 <= dc <= 6
                    on_border = dr in (0, 6) or dc in (0, 6)
                    in_center = 2 <= dr <= 4 and 2 <= dc <= 4
                    set_fn(r, c, in_outer and (on_border or in_center))

    # Timing patterns
    for i in range(8, size - 8):
        set_fn(6, i, i % 2 == 0)
        set_fn(i, 6, i % 2 == 0)

    # Alignment patterns
    for ar in align:
        for ac in align:
            if func[ar][ac]:
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    val = max(abs(dr), abs(dc)) != 1
                    set_fn(ar + dr, ac + dc, val)

    # Reserve format info + dark module
    for i in range(9):
        if i != 6:
            set_fn(8, i, False)
            set_fn(i, 8, False)
    for i in range(8):
        set_fn(8, size - 1 - i, False)
        set_fn(size - 1 - i, 8, False)
    set_fn(size - 8, 8, True)

    # Version info for v >= 7
    if ver in _QR_VERSION_INFO:
        vbits = _QR_VERSION_INFO[ver]
        for i in range(18):
            bit = bool((vbits >> i) & 1)
            r = i // 3
            c = size - 11 + (i % 3)
            set_fn(r, c, bit)
            set_fn(c, r, bit)

    # 4. Place data bits (zigzag from bottom-right)
    all_bits = []
    for byte in stream:
        for shift in range(7, -1, -1):
            all_bits.append(bool((byte >> shift) & 1))

    bit_idx = 0
    upward = True
    col = size - 1
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(size - 1, -1, -1) if upward else range(size)
        for r in rows:
            for dc in (0, -1):
                c = col + dc
                if not func[r][c]:
                    grid[r][c] = all_bits[bit_idx] if bit_idx < len(all_bits) else False
                    bit_idx += 1
        col -= 2
        upward = not upward

    # 5. Apply mask 0 ((r + c) % 2 == 0) — evaluate masks 0..7 and pick lowest penalty
    mask_fns = (
        lambda r, c: (r + c) % 2 == 0,
        lambda r, c: r % 2 == 0,
        lambda r, c: c % 3 == 0,
        lambda r, c: (r + c) % 3 == 0,
        lambda r, c: (r // 2 + c // 3) % 2 == 0,
        lambda r, c: (r * c) % 2 + (r * c) % 3 == 0,
        lambda r, c: ((r * c) % 2 + (r * c) % 3) % 2 == 0,
        lambda r, c: ((r + c) % 2 + (r * c) % 3) % 2 == 0,
    )

    def apply_format(mat: list[list[bool]], mask_id: int) -> None:
        # EC level L = 01
        fb = _qr_format_bits(0b01, mask_id)
        for i in range(6):
            mat[8][i] = bool((fb >> (14 - i)) & 1)
        mat[8][7] = bool((fb >> 8) & 1)
        mat[8][8] = bool((fb >> 7) & 1)
        mat[7][8] = bool((fb >> 6) & 1)
        for i in range(6):
            mat[5 - i][8] = bool((fb >> (5 - i)) & 1)
        for i in range(8):
            mat[8][size - 8 + i] = bool((fb >> (7 - i)) & 1)
        for i in range(7):
            mat[size - 7 + i][8] = bool((fb >> (14 - i)) & 1)

    def penalty(mat: list[list[bool]]) -> int:
        score = 0
        # Rule 1: adjacent runs >= 5
        for r in range(size):
            run = 1
            for c in range(1, size):
                if mat[r][c] == mat[r][c - 1]:
                    run += 1
                    if run == 5:
                        score += 3
                    elif run > 5:
                        score += 1
                else:
                    run = 1
        for c in range(size):
            run = 1
            for r in range(1, size):
                if mat[r][c] == mat[r - 1][c]:
                    run += 1
                    if run == 5:
                        score += 3
                    elif run > 5:
                        score += 1
                else:
                    run = 1
        # Rule 2: 2x2 blocks
        for r in range(size - 1):
            for c in range(size - 1):
                v = mat[r][c]
                if v == mat[r][c + 1] == mat[r + 1][c] == mat[r + 1][c + 1]:
                    score += 3
        # Rule 4: dark/light balance
        dark = sum(sum(row) for row in mat)
        pct = abs(dark * 100 // (size * size) - 50) // 5
        score += pct * 10
        return score

    best_mat = None
    best_score = 10**9
    for mask_id, mfn in enumerate(mask_fns):
        cand = [
            [(not grid[r][c]) if (not func[r][c] and mfn(r, c)) else grid[r][c] for c in range(size)]
            for r in range(size)
        ]
        apply_format(cand, mask_id)
        sc = penalty(cand)
        if sc < best_score:
            best_score = sc
            best_mat = cand
    return best_mat


def render_qr_ascii(text: str) -> str:
    """Render a compact Unicode half-block ASCII QR code for CLI login."""
    mat = encode_qr_matrix(text)
    border = 2
    n = len(mat)
    padded = [[False] * (n + border * 2) for _ in range(border)]
    for row in mat:
        padded.append([False] * border + row + [False] * border)
    padded.extend([[False] * (n + border * 2) for _ in range(border)])
    if len(padded) % 2 == 1:
        padded.append([False] * (n + border * 2))
    lines = []
    for r in range(0, len(padded), 2):
        top, bot = padded[r], padded[r + 1]
        chars = []
        for t, b in zip(top, bot):
            if t and b:
                chars.append(' ')
            elif t and not b:
                chars.append('▄')
            elif not t and b:
                chars.append('▀')
            else:
                chars.append('█')
        lines.append(''.join(chars))
    return '\n'.join(lines)


def _load_ui_font(size: int) -> ImageFont.ImageFont:
    candidates = (
        '/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc',
        '/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc',
        '/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc',
        '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf',
        'C:/Windows/Fonts/msyh.ttc',
        'C:/Windows/Fonts/simhei.ttf',
        '/System/Library/Fonts/PingFang.ttc',
    )
    for path in candidates:
        if os.path.isfile(path):
            try:
                return ImageFont.truetype(path, size)
            except Exception:
                continue
    return ImageFont.load_default()


def render_qr_login_jpeg(
    qr_url: str,
    status_text: str,
    subtitle: str = '请使用手机「哔哩哔哩 App」扫描二维码并确认登录',
    quality: int = 85,
) -> bytes:
    """
    Render a clean 1280x720 JPEG card showing the Bilibili QR code and live scan status,
    compatible with APC's existing `/api/mod/apc/cloud/screen` viewer.
    """
    w, h = SCREEN_SIZE
    img = Image.new('RGB', (w, h), (18, 22, 30))
    draw = ImageDraw.Draw(img)

    title_font = _load_ui_font(34)
    sub_font = _load_ui_font(22)
    status_font = _load_ui_font(24)

    # Header text
    draw.text(
        (w // 2, 72),
        'Bilibili 云游戏扫码登录（原生协议 · 免模拟器）',
        fill=(241, 245, 249),
        font=title_font,
        anchor='mm',
    )
    draw.text((w // 2, 122), subtitle, fill=(148, 163, 184), font=sub_font, anchor='mm')

    # QR code box
    if qr_url:
        mat = encode_qr_matrix(qr_url)
        n = len(mat)
        quiet = 3
        total = n + quiet * 2
        box_px = 380
        cell = max(4, box_px // total)
        qr_px = cell * total
        x0 = (w - qr_px) // 2
        y0 = 165
        pad_px = 18
        draw.rounded_rectangle(
            (x0 - pad_px, y0 - pad_px, x0 + qr_px + pad_px, y0 + qr_px + pad_px),
            radius=16,
            fill=(255, 255, 255),
        )
        for r, row in enumerate(mat):
            py = y0 + (r + quiet) * cell
            for c, dark in enumerate(row):
                if dark:
                    px = x0 + (c + quiet) * cell
                    draw.rectangle((px, py, px + cell - 1, py + cell - 1), fill=(15, 23, 42))

    # Live status pill at bottom
    st_color = (74, 222, 128) if '成功' in status_text else (96, 165, 250)
    draw.text((w // 2, 620), status_text, fill=st_color, font=status_font, anchor='mm')
    draw.text(
        (w // 2, 668),
        '凭证仅保存在本机 config/cloud_profile 目录，点击画面可刷新二维码',
        fill=(100, 116, 139),
        font=_load_ui_font(18),
        anchor='mm',
    )

    buf = io.BytesIO()
    img.save(buf, format='JPEG', quality=int(quality))
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Crypto & Signing Helpers
# ---------------------------------------------------------------------------

def bili_sign_params(params: dict, appkey: str = BILI_APPKEY, appsec: str = BILI_APPSEC) -> dict[str, str]:
    """Attach Bilibili standard App API `appkey`, `ts`, and MD5 `sign`."""
    signed = {k: str(v) for k, v in params.items() if v is not None}
    signed['appkey'] = appkey
    signed.setdefault('ts', str(int(time.time())))
    query = urllib.parse.urlencode(sorted(signed.items()))
    signed['sign'] = hashlib.md5((query + appsec).encode('utf-8')).hexdigest()
    return signed


def decrypt_bili_access_sec_key(hex_cipher: str, aes_key: bytes = BILI_SECRET_AES_KEY) -> str:
    """Decrypt Bilibili `credentials.access_sec_key` (AES-192-CBC PKCS7, hex-encoded)."""
    cipher = AES.new(aes_key, AES.MODE_CBC, BILI_SECRET_AES_IV)
    plain = unpad(cipher.decrypt(bytes.fromhex(hex_cipher)), 16)
    return plain.decode('utf-8')


def generate_haima_ctoken(
    pkg_name: str,
    user_id: str,
    user_token: str,
    access_key_id: str,
    channel_id: str,
    access_key_hex: str,
) -> str:
    """Compute Haima `cToken = sha1(AES_ECB_PKCS5(userId+userToken+pkgName+accessKeyId+channelId, accessKey)).hex()`."""
    raw = f'{user_id}{user_token}{pkg_name}{access_key_id}{channel_id}'.encode('utf-8')
    key = bytes.fromhex(access_key_hex)
    enc = AES.new(key, AES.MODE_ECB).encrypt(pad(raw, 16))
    return hashlib.sha1(enc).hexdigest()


def haima_aes_encrypt(plaintext: str, key_str: str) -> str:
    cipher = AES.new(key_str.encode('utf-8'), AES.MODE_ECB)
    return base64.b64encode(cipher.encrypt(pad(plaintext.encode('utf-8'), 16))).decode('ascii')


def haima_aes_decrypt(b64_cipher: str, key_str: str) -> str:
    cipher = AES.new(key_str.encode('utf-8'), AES.MODE_ECB)
    return unpad(cipher.decrypt(base64.b64decode(b64_cipher)), 16).decode('utf-8')


def _http_post_form(url: str, params: dict, headers: dict | None = None, timeout: float = 15.0) -> dict:
    data = urllib.parse.urlencode(params).encode('utf-8')
    hdrs = {'User-Agent': BILI_USER_AGENT, 'Content-Type': 'application/x-www-form-urlencoded; charset=UTF-8'}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, data=data, headers=hdrs)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode('utf-8'))


def _http_get_json(url: str, params: dict | None = None, headers: dict | None = None, timeout: float = 15.0) -> dict:
    full_url = f'{url}?{urllib.parse.urlencode(params)}' if params else url
    hdrs = {'User-Agent': BILI_USER_AGENT}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(full_url, headers=hdrs)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode('utf-8'))


# ---------------------------------------------------------------------------
# Token persistence (per APC config under config/cloud_profile/<config>/)
# ---------------------------------------------------------------------------

def bili_token_path(config_name: str) -> str:
    return os.path.join(cloud_profile_dir(config_name), BILI_TOKEN_FILE)


def load_bili_token(config_name: str) -> dict | None:
    path = bili_token_path(config_name)
    if not os.path.isfile(path):
        return None
    try:
        with open(path, encoding='utf-8') as f:
            data = json.load(f)
        if isinstance(data, dict) and data.get('access_token') and data.get('mid'):
            return data
    except (OSError, json.JSONDecodeError) as e:
        logger.warning(f'Failed to read Bilibili cloud token {path}: {e}')
    return None


def save_bili_token(config_name: str, token_data: dict) -> None:
    path = bili_token_path(config_name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f'{path}.tmp.{os.getpid()}'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(token_data, f, ensure_ascii=False, indent=2)
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, path)


def clear_bili_token(config_name: str) -> None:
    path = bili_token_path(config_name)
    if os.path.isfile(path):
        try:
            os.unlink(path)
        except OSError:
            pass


# ---------------------------------------------------------------------------
# Bilibili Passport QR Auth & Cloud Game v2 API Client
# ---------------------------------------------------------------------------

def request_bili_tv_qr() -> tuple[str, str]:
    """Request a fresh Bilibili App/TV QR login `(auth_code, qr_url)`."""
    res = _http_post_form(BILI_PASSPORT_QR_AUTH, bili_sign_params({'local_id': '0'}))
    if res.get('code') != 0 or not (res.get('data') or {}).get('auth_code'):
        raise RuntimeError(f'Bilibili QR request failed: code={res.get("code")} msg={res.get("message")}')
    data = res['data']
    return str(data['auth_code']), str(data['url'])


def poll_bili_tv_qr(auth_code: str) -> tuple[str, dict | None]:
    """
    Poll Bilibili QR login state.
    Returns `(state, token_dict)` where `state` is `'ok'`, `'waiting'`, `'scanned'`, `'expired'`, or `'error'`.
    """
    res = _http_post_form(BILI_PASSPORT_QR_POLL, bili_sign_params({'auth_code': auth_code, 'local_id': '0'}))
    code = res.get('code')
    data = res.get('data') or {}
    if code == 0 and data.get('access_token'):
        tok = {
            'mid': str(data.get('mid', '')),
            'access_token': str(data['access_token']),
            'refresh_token': str(data.get('refresh_token', '')),
            'expires_in': int(data.get('expires_in') or 0),
            'obtained_at': int(time.time()),
            'appkey': BILI_APPKEY,
        }
        return 'ok', tok
    if code == 86038:
        return 'expired', None
    if code == 86090:
        return 'scanned', None
    if code == 86039:
        return 'waiting', None
    return 'error', {'code': code, 'message': res.get('message', '')}


class BiliCloudApiClient:
    """Stateless HTTP client for Bilibili Cloud Game v2 endpoints."""

    def __init__(self, mid: str, access_key: str, buvid: str = ''):
        self.mid = str(mid)
        self.access_key = str(access_key)
        self.buvid = buvid or ('XY' + hashlib.md5(self.mid.encode('utf-8')).hexdigest().upper())

    def _common_params(self) -> dict[str, str]:
        return {
            'sdk_type': '1',
            'cur_host': 'app',
            'request_id': str(uuid.uuid4()),
            'client': 'android',
            'access_key': self.access_key,
            'uid': self.mid,
            'mobi_app': 'android',
            'platform': 'android',
            'build': '8350300',
            'channel': BILI_CHANNEL_ID,
            'buvid': self.buvid,
        }

    def post(self, endpoint: str, fields: dict) -> dict:
        params = self._common_params()
        for k, v in fields.items():
            if v is not None:
                params[k] = str(v)
        signed = bili_sign_params(params)
        return _http_post_form(
            BILI_CLOUD_API_BASE + endpoint,
            signed,
            headers={'Referer': 'https://www.biligame.com'},
        )

    def get(self, endpoint: str, query: dict) -> dict:
        params = self._common_params()
        for k, v in query.items():
            if v is not None:
                params[k] = str(v)
        return _http_get_json(
            BILI_CLOUD_API_BASE + endpoint,
            params,
            headers={'Referer': 'https://www.biligame.com'},
        )

    def get_channels(self, game_base_id: int = BILI_GAME_BASE_ID) -> list[dict]:
        res = self.get('v2/game/channels', {'game_base_id': game_base_id})
        if res.get('code') != 0:
            raise RuntimeError(f'Bilibili channels error: code={res.get("code")} msg={res.get("message")}')
        return list((res.get('data') or {}).get('channels') or [])

    def get_balance(self, game_base_id: int = BILI_GAME_BASE_ID) -> dict:
        res = self.post('v2/user/balance', {'user_id': self.mid, 'game_base_id': game_base_id})
        if res.get('code') == -101:
            raise NeedPlayerError('cloud_login', 'B站云游戏登录已过期，请重新扫码登录')
        if res.get('code') != 0:
            raise RuntimeError(f'Bilibili balance error: code={res.get("code")} msg={res.get("message")}')
        return res.get('data') or {}

    def acquire(
        self,
        game_base_id: int = BILI_GAME_BASE_ID,
        priority: int = 0,
        kick_enabled: bool = True,
    ) -> dict:
        res = self.post(
            'v2/game/acquire',
            {
                'game_base_id': game_base_id,
                'region_infos': '',
                'kick_enabled': 'true' if kick_enabled else 'false',
                'game_provider_type': 'HAIMA',
                'kv_id': BILI_SECRET_KV_ID,
                'priority': int(priority),
            },
        )
        code = res.get('code')
        if code == -101:
            raise NeedPlayerError('cloud_login', 'B站云游戏登录已过期，请重新扫码登录')
        if code != 0:
            raise RuntimeError(f'Bilibili acquire failed: code={code} msg={res.get("message")}')
        return res.get('data') or {}

    def queue_status(self, session_id: str, game_base_id: int = BILI_GAME_BASE_ID) -> dict:
        res = self.post(
            'v2/game/queue/status',
            {
                'game_base_id': game_base_id,
                'region_infos': '',
                'session_id': session_id,
                'kv_id': BILI_SECRET_KV_ID,
            },
        )
        if res.get('code') != 0:
            raise RuntimeError(f'Bilibili queue/status failed: code={res.get("code")} msg={res.get("message")}')
        return res.get('data') or {}

    def enter(self, session_id: str, foreign_session_id: str, game_base_id: int = BILI_GAME_BASE_ID) -> dict:
        return self.post(
            'v2/game/enter',
            {
                'game_base_id': game_base_id,
                'session_id': session_id,
                'foreign_session_id': str(foreign_session_id),
            },
        )

    def heartbeat(self, session_id: str, game_base_id: int = BILI_GAME_BASE_ID) -> dict:
        return self.post(
            'v2/game/heartbeat',
            {
                'game_base_id': game_base_id,
                'session_id': session_id,
            },
        )

    def exit(
        self,
        session_id: str,
        foreign_session_id: str = '',
        reason: str = 'USER_EXIT',
        game_base_id: int = BILI_GAME_BASE_ID,
    ) -> dict:
        return self.post(
            'v2/game/exit',
            {
                'game_base_id': game_base_id,
                'session_id': session_id,
                'foreign_session_id': str(foreign_session_id or ''),
                'reason': reason,
            },
        )


def _parse_vip_days(period_text: str) -> int:
    s = str(period_text or '').strip()
    digits = ''.join(ch for ch in s if ch.isdigit())
    return int(digits) if digits else 0


def sync_bili_session_meta(config_name: str, mid: str, balance: dict | None = None, free_seconds: int = 0) -> dict:
    """Persist non-secret Bilibili account summary to `session_meta.json` for APC UI."""
    bal = balance or {}
    avail_sec = int(bal.get('available_seconds') or 0)
    acct_sec = int(bal.get('account_balance') or 0)
    total_sec = max(avail_sec, acct_sec, int(free_seconds or 0))
    vip_days = _parse_vip_days(bal.get('game_pass_remain_period_text', ''))
    meta = {
        'logged_in': True,
        'provider': 'bilibili',
        'uid_masked': mask_uid(mid),
        'free_minutes': total_sec // 60,
        'paid_minutes': 0,
        'unlimited_card': vip_days > 0,
        'unlimited_days': vip_days,
        'browser_path': 'native-protocol',
        'updated_at': int(time.time()),
    }
    write_session_meta(config_name, meta)
    return meta


def verify_bili_saved_session(config_name: str) -> dict:
    """Verify persisted Bilibili `access_token` via `v2/user/balance` and refresh `session_meta.json`."""
    tok = load_bili_token(config_name)
    if tok is None:
        meta = {'logged_in': False, 'provider': 'bilibili', 'browser_path': 'native-protocol'}
        write_session_meta(config_name, meta)
        return meta
    api = BiliCloudApiClient(tok['mid'], tok['access_token'])
    try:
        bal = api.get_balance()
        return sync_bili_session_meta(config_name, tok['mid'], bal)
    except RequestHumanTakeover:
        meta = {'logged_in': False, 'provider': 'bilibili', 'browser_path': 'native-protocol'}
        write_session_meta(config_name, meta)
        return meta


# ---------------------------------------------------------------------------
# Interactive Bilibili QR Login Session (drop-in for CloudLoginManager & GUI)
# ---------------------------------------------------------------------------

class BiliCloudLoginSession:
    """
    Browserless Bilibili QR login session implementing the same interface as `CloudLoginSession`.
    Renders the QR code directly as a 1280x720 JPEG for `/api/mod/apc/cloud/screen`.
    """

    def __init__(self, config_name: str, headless: bool = True):
        self.config_name = config_name
        self.headless = bool(headless)
        self.provider = 'bilibili'
        self.target_url = 'bilibili://game_center/cloud_game_v2'
        self.browser_path = 'native-protocol'
        self.profile_dir = cloud_profile_dir(config_name)

        self._lock = threading.Lock()
        self._active = False
        self._state = 'starting'
        self._message = '正在生成哔哩哔哩扫码二维码...'
        self._auth_code = ''
        self._qr_url = ''
        self._qr_created_at = 0.0
        self._last_poll_at = 0.0
        self._account: dict | None = None
        self._cached_jpeg: bytes | None = None
        self._cached_key: tuple[str, str] | None = None

    @property
    def is_active(self) -> bool:
        return self._active

    def _refresh_qr_locked(self) -> None:
        auth_code, qr_url = request_bili_tv_qr()
        self._auth_code = auth_code
        self._qr_url = qr_url
        self._qr_created_at = time.time()
        self._state = 'ready'
        self._message = '请使用手机「哔哩哔哩 App」扫描二维码并确认登录'
        self._cached_jpeg = None
        self._cached_key = None

    def start(self) -> dict:
        with self._lock:
            self._active = True
            self._account = None
            try:
                self._refresh_qr_locked()
            except Exception as e:
                self._state = 'error'
                self._message = f'生成 B 站二维码失败：{e}'
                self._active = False
                raise
            return self.snapshot_locked()

    def poll_login(self, auto_open_dialog: bool = False) -> dict:
        with self._lock:
            if not self._active:
                return self.snapshot_locked()
            if self._state == 'logged_in':
                return self.snapshot_locked()
            now = time.time()
            # Rate-limit upstream passport polling to once per 1.5s
            if now - self._last_poll_at < 1.5 and self._auth_code:
                return self.snapshot_locked()
            self._last_poll_at = now
            if not self._auth_code or now - self._qr_created_at > 165.0:
                try:
                    self._refresh_qr_locked()
                except Exception as e:
                    self._message = f'刷新二维码失败：{e}'
                return self.snapshot_locked()

            try:
                st, payload = poll_bili_tv_qr(self._auth_code)
            except Exception as e:
                logger.warning(f'BiliCloudLoginSession poll error: {e}')
                return self.snapshot_locked()

            if st == 'ok' and payload:
                save_bili_token(self.config_name, payload)
                try:
                    api = BiliCloudApiClient(payload['mid'], payload['access_token'])
                    bal = api.get_balance()
                except Exception as e:
                    logger.warning(f'Bili balance fetch after QR login failed: {e}')
                    bal = {}
                meta = sync_bili_session_meta(self.config_name, payload['mid'], bal)
                self._account = meta
                self._state = 'logged_in'
                self._message = f'B 站登录成功！（UID: {meta["uid_masked"]}）'
                self._cached_jpeg = None
            elif st == 'scanned':
                self._state = 'ready'
                self._message = '已扫码，请在手机哔哩哔哩 App 上点击「确认登录」...'
            elif st == 'expired':
                try:
                    self._refresh_qr_locked()
                    self._message = '二维码已过期，已自动刷新，请重新扫码'
                except Exception as e:
                    self._state = 'error'
                    self._message = f'二维码过期且刷新失败：{e}'
            elif st == 'error':
                msg = (payload or {}).get('message', '')
                self._message = f'等待扫码... ({msg})'
            return self.snapshot_locked()

    def capture_jpeg(self, quality: int = 80) -> bytes | None:
        with self._lock:
            if not self._active:
                return None
            key = (self._qr_url, self._message)
            if self._cached_jpeg is not None and self._cached_key == key:
                return self._cached_jpeg
            sub = (
                '登录已完成，可直接切回任务列表启动运行'
                if self._state == 'logged_in'
                else '请使用手机「哔哩哔哩 App」扫描二维码并确认登录'
            )
            jpeg = render_qr_login_jpeg(self._qr_url, self._message, subtitle=sub, quality=quality)
            self._cached_jpeg = jpeg
            self._cached_key = key
            return jpeg

    def send_mouse(self, event_type: str, x: float, y: float, button: str = 'left', click_count: int = 1) -> None:
        # Clicking the QR image refreshes the QR code when not logged in
        if event_type == 'mousePressed':
            with self._lock:
                if self._active and self._state != 'logged_in':
                    try:
                        self._refresh_qr_locked()
                        self._message = '已刷新二维码，请使用哔哩哔哩 App 扫码'
                    except Exception as e:
                        self._message = f'刷新二维码失败：{e}'

    def send_text(self, text: str) -> None:
        return

    def send_key(self, key: str) -> None:
        return

    def fill_phone_and_send_sms(self, phone: str) -> dict:
        raise ValueError('B 站云游戏请直接使用手机哔哩哔哩 App 扫描画面中的二维码登录')

    def submit_sms_code(self, code: str) -> dict:
        raise ValueError('B 站云游戏请直接使用手机哔哩哔哩 App 扫描画面中的二维码登录')

    def snapshot_locked(self) -> dict:
        return {
            'config_name': self.config_name,
            'active': self._active,
            'headless': self.headless,
            'provider': self.provider,
            'target_url': self.target_url,
            'state': self._state,
            'message': self._message,
            'url': self._qr_url,
            'account': self._account,
            'qr_url': self._qr_url,
        }

    def snapshot(self) -> dict:
        with self._lock:
            return self.snapshot_locked()

    def close(self) -> dict:
        with self._lock:
            self._active = False
            if self._state != 'logged_in':
                self._state = 'closed'
                self._message = '登录窗口已关闭'
            return self.snapshot_locked()


def _read_der_tlv(data: bytes, pos: int) -> tuple[int, bytes, int]:
    tag = data[pos]
    pos += 1
    length = data[pos]
    pos += 1
    if length & 0x80:
        nbytes = length & 0x7F
        length = int.from_bytes(data[pos:pos + nbytes], 'big')
        pos += nbytes
    end = pos + length
    return tag, data[pos:end], end


def _parse_rsa_spki_public_key(spki_b64: str) -> tuple[int, int]:
    """Parse a base64 X.509 SubjectPublicKeyInfo RSA public key into `(n, e)` without external libs."""
    der = base64.b64decode(spki_b64)
    tag, seq, _ = _read_der_tlv(der, 0)
    if tag != 0x30:
        raise ValueError('Invalid SPKI DER: expected SEQUENCE')
    # Skip AlgorithmIdentifier SEQUENCE, read BIT STRING containing RSAPublicKey
    _, _, pos = _read_der_tlv(seq, 0)
    tag, bitstr, _ = _read_der_tlv(seq, pos)
    if tag != 0x03 or not bitstr or bitstr[0] != 0:
        raise ValueError('Invalid SPKI DER: expected BIT STRING')
    tag, pubseq, _ = _read_der_tlv(bitstr[1:], 0)
    if tag != 0x30:
        raise ValueError('Invalid RSAPublicKey DER')
    tag_n, n_bytes, pos2 = _read_der_tlv(pubseq, 0)
    tag_e, e_bytes, _ = _read_der_tlv(pubseq, pos2)
    if tag_n != 0x02 or tag_e != 0x02:
        raise ValueError('Invalid RSAPublicKey INTEGER fields')
    return int.from_bytes(n_bytes, 'big'), int.from_bytes(e_bytes, 'big')


def rsa_pkcs1_v15_encrypt_b64(plaintext: str, spki_b64: str = BILI_CLOUD_RSA_PUBKEY) -> str:
    """Encrypt UTF-8 plaintext with RSA/ECB/PKCS1Padding (RFC 8017) and return base64 string."""
    n, e = _parse_rsa_spki_public_key(spki_b64)
    k = (n.bit_length() + 7) // 8
    msg = plaintext.encode('utf-8')
    if len(msg) > k - 11:
        raise ValueError(f'Plaintext too long for RSA key ({len(msg)} > {k - 11})')
    ps_len = k - len(msg) - 3
    ps = bytearray()
    while len(ps) < ps_len:
        chunk = os.urandom(ps_len - len(ps) + 8)
        for b in chunk:
            if b != 0:
                ps.append(b)
                if len(ps) >= ps_len:
                    break
    em = b'\x00\x02' + bytes(ps) + b'\x00' + msg
    c = pow(int.from_bytes(em, 'big'), e, n)
    return base64.b64encode(c.to_bytes(k, 'big')).decode('ascii')


# ---------------------------------------------------------------------------
# Thread-safe RFC 6455 WebSocket Client (stdlib ssl/socket + wsproto)
# ---------------------------------------------------------------------------

class _HaimaWS:
    """Minimal synchronous/threaded WebSocket client for Haima Access & Instance WS."""

    def __init__(self, url: str, timeout: float = 15.0):
        parsed = urllib.parse.urlparse(url)
        host = parsed.hostname or ''
        port = parsed.port or (443 if parsed.scheme == 'wss' else 80)
        target = parsed.path or '/'
        if parsed.query:
            target += '?' + parsed.query
        raw_sock = socket.create_connection((host, port), timeout=timeout)
        if parsed.scheme == 'wss':
            ctx = ssl.create_default_context()
            self._sock = ctx.wrap_socket(raw_sock, server_hostname=host)
        else:
            self._sock = raw_sock
        self._sock.setblocking(True)
        self._sock.settimeout(timeout)
        self._conn = wsproto.WSConnection(wsproto.connection.ConnectionType.CLIENT)
        self._send_lock = threading.Lock()
        self._pending_events: collections.deque = collections.deque()
        self._closed = False

        host_hdr = host if port in (80, 443) else f'{host}:{port}'
        self._raw_send(self._conn.send(wsproto.events.Request(host=host_hdr, target=target)))
        while True:
            chunk = self._sock.recv(4096)
            if not chunk:
                self.close()
                raise ConnectionError('WebSocket closed during handshake')
            self._conn.receive_data(chunk)
            for ev in self._conn.events():
                if isinstance(ev, wsproto.events.AcceptConnection):
                    return
                if isinstance(ev, wsproto.events.RejectConnection):
                    self.close()
                    raise ConnectionError(f'WebSocket handshake rejected: HTTP {ev.status_code}')
                self._pending_events.append(ev)

    @property
    def is_open(self) -> bool:
        return not self._closed

    def _raw_send(self, data: bytes) -> None:
        if not data:
            return
        with self._send_lock:
            if self._closed:
                raise ConnectionError('WebSocket is closed')
            self._sock.sendall(data)

    def send_text(self, text: str) -> None:
        with self._send_lock:
            if self._closed:
                raise ConnectionError('WebSocket is closed')
            payload = self._conn.send(wsproto.events.TextMessage(data=text))
            self._sock.sendall(payload)

    def send_ping(self, payload: bytes = b'hb') -> None:
        with self._send_lock:
            if self._closed:
                return
            frame = self._conn.send(wsproto.events.Ping(payload=payload))
            self._sock.sendall(frame)

    def recv_text(self, timeout: float = 2.0) -> str | None:
        """
        Receive one complete text message.
        Returns `''` on timeout, `None` when closed by peer.
        """
        if self._closed:
            return None
        parts: list[str] = []
        deadline = time.monotonic() + timeout
        while True:
            while self._pending_events:
                ev = self._pending_events.popleft()
                if isinstance(ev, wsproto.events.TextMessage):
                    parts.append(ev.data)
                    if ev.message_finished:
                        return ''.join(parts)
                elif isinstance(ev, wsproto.events.Ping):
                    try:
                        with self._send_lock:
                            if not self._closed:
                                self._sock.sendall(self._conn.send(ev.response()))
                    except OSError:
                        self.close()
                        return None
                elif isinstance(ev, wsproto.events.CloseConnection):
                    self.close()
                    return None
            rem = deadline - time.monotonic()
            if rem <= 0:
                return ''
            try:
                ready, _, _ = select.select([self._sock], [], [], rem)
            except (OSError, ValueError):
                self.close()
                return None
            if not ready:
                return ''
            try:
                chunk = self._sock.recv(65536)
            except OSError:
                self.close()
                return None
            if not chunk:
                self.close()
                return None
            self._conn.receive_data(chunk)
            self._pending_events.extend(self._conn.events())

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            with self._send_lock:
                self._sock.sendall(self._conn.send(wsproto.events.CloseConnection(code=1000)))
        except Exception:
            pass
        try:
            self._sock.close()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Haima HMCP SaaS Control Plane Client
# ---------------------------------------------------------------------------

class HaimaSaasClient:
    """Encrypted JSON REST client for Haima HMCP SaaS (`https://saas-rel.haimawan.com/s/rest/api`)."""

    def __init__(self, access_key_id: str, channel_id: str = BILI_CHANNEL_ID, did: str = ''):
        self.access_key_id = access_key_id
        self.channel_id = channel_id
        self.did = str(did or '')
        self.cid = ''
        self.server_key = ''

    def post(self, act_id: int, data_obj: dict, use_server_key: bool = False) -> tuple[dict, dict]:
        rand_key = ''.join(random.choices('abcdefghijklmnopqrstuvwxyz0123456789', k=16))
        if use_server_key and self.server_key and self.cid:
            enc_key = self.server_key.lower()
            action_rand = self.cid
        else:
            enc_key = (HAIMA_AES_PREFIX + rand_key).lower()
            action_rand = rand_key

        client_obj = {
            'accessKeyID': self.access_key_id,
            'channel': self.channel_id,
            'clientPkgName': HAIMA_CLIENT_PKG,
            'sdkVersion': HAIMA_SDK_VERSION,
        }
        device_obj = {
            'brand': 'Google',
            'model': 'Pixel 7',
            'osName': 'Android',
            'osType': 2,
            'osVersion': '13',
            'isWifi': '1',
            'networkType': 'wifi',
            'language': 'zh_CN',
            'androidInfo': {},
            'screenInfo': {'dpi': '320', 'resolution': f'{SCREEN_SIZE[0]}x{SCREEN_SIZE[1]}'},
        }
        post_json = {
            'action': {
                'actId': int(act_id),
                'protocol': HAIMA_PROTOCOL_VERSION,
                'transId': str(int(time.time() * 1000) + random.randint(0, 9999)),
                'did': self.did,
                'sdkType': 2,
                'clientTransId': uuid.uuid4().hex,
                'random': action_rand,
            },
            'client': haima_aes_encrypt(json.dumps(client_obj, separators=(',', ':')), enc_key),
            'device': haima_aes_encrypt(json.dumps(device_obj, separators=(',', ':')), enc_key),
            'data': haima_aes_encrypt(json.dumps(data_obj, separators=(',', ':')), enc_key),
            'language': 'zh_CN',
        }
        body = json.dumps(post_json, separators=(',', ':')).encode('utf-8')
        req = urllib.request.Request(
            HAIMA_SAAS_URL,
            data=body,
            headers={'Content-Type': 'application/json; charset=utf-8', 'User-Agent': 'Dalvik/2.1.0'},
        )
        with urllib.request.urlopen(req, timeout=15.0) as resp:
            raw = json.loads(resp.read().decode('utf-8'))
        if raw.get('data'):
            if use_server_key and self.server_key:
                dec_key = self.server_key.lower()
            else:
                resp_rand = (raw.get('action') or {}).get('random') or rand_key
                dec_key = (HAIMA_AES_PREFIX + resp_rand).lower()
            dec = json.loads(haima_aes_decrypt(raw['data'], dec_key))
            return raw, dec
        return raw, raw

    def get_device_id(self) -> str:
        raw, dec = self.post(HAIMA_ACT_GET_DEVICE_ID, {'type': 2, 'envType': 'Formal'})
        if raw.get('code') != 0 or not dec.get('did'):
            raise RuntimeError(f'Haima getDeviceId failed: code={raw.get("code")} msg={raw.get("msg")}')
        self.did = str(dec['did'])
        return self.did

    def get_configure(self, pkg_name: str, stream_type: str = 'RTMP') -> dict:
        raw, dec = self.post(
            HAIMA_ACT_GET_CONFIGURE,
            {
                'accessKeyId': self.access_key_id,
                'packageName': pkg_name,
                'appChannel': self.channel_id,
                'envType': 'Formal',
                'streamingTypes': [stream_type],
            },
        )
        if raw.get('code') != 0:
            raise RuntimeError(f'Haima getConfigure failed: code={raw.get("code")} msg={raw.get("msg")}')
        return dec

    def get_cloud_service_v2(
        self,
        pkg_name: str,
        user_id: str,
        user_token: str,
        c_token: str,
        playing_time_ms: int = 7200000,
        priority: int = 100,
        resolution_id: str = '1',
        bit_rate: int = 6400000,
        frame_rate: int = 60,
        stream_type: str = 'RTMP',
    ) -> dict:
        raw, dec = self.post(
            HAIMA_ACT_GET_CLOUD_SERVICE_V2,
            {
                'ahead': False,
                'cid': '',
                'pkgName': pkg_name,
                'appChannel': self.channel_id,
                'channel': self.channel_id,
                'userInfo': {
                    'userId': str(user_id),
                    'token': str(user_token),
                    'uLevel': 0,
                    'userType': 0,
                },
                'configInfo': BILI_CONFIG_INFO,
                'cToken': c_token,
                'envType': 'Formal',
                'playingTime': int(playing_time_ms),
                'priority': int(priority),
                'resolution': str(resolution_id),
                'bitRate': int(bit_rate),
                'frameRate': int(frame_rate),
                'clientType': 2,
                'orientation': 0,  # 0 = LANDSCAPE
                'isArchive': False,
                'noInputTimeout': 600,
                'syncRefresh': True,
                'viewResolution': f'{SCREEN_SIZE[0]}x{SCREEN_SIZE[1]}',
                'streamingTypes': [stream_type],
                'support2k': False,
                'imeType': 1,
                'clientImeType': 1,
                'h264SeiDataReportEnable': False,
            },
        )
        if raw.get('code') != 0 or not dec.get('cid'):
            raise RuntimeError(f'Haima getCloudServiceV2 failed: code={raw.get("code")} msg={raw.get("msg")}')
        self.cid = str(dec['cid'])
        self.server_key = str(dec.get('secretKey') or '')
        return dec

    def stop_cloud_service(self) -> dict:
        if not self.cid or not self.server_key:
            return {}
        _, dec = self.post(
            HAIMA_ACT_STOP_SERVICE,
            {'cid': self.cid, 'envType': 'Formal', 'archiveMinSeconds': 0},
            use_server_key=True,
        )
        return dec


def _select_haima_resolution(cfg: dict, quality: str = 'raw', fps: int = 30) -> tuple[str, int, int]:
    """Choose `(resolution_id, bit_rate, frame_rate)` from Haima `resolutionInfo` list."""
    tiers = [t for t in (cfg.get('resolutionInfo') or []) if isinstance(t, dict) and str(t.get('close', '0')) != '1']
    if not tiers:
        return '1', 6400000, int(fps)
    # Sort descending by bitRate so index 0 is highest quality
    tiers.sort(key=lambda t: int(t.get('bitRate') or 0), reverse=True)
    idx_map = {'raw': 0, 'uhd': 0, 'hd': 1, 'sd': 2}
    idx = min(idx_map.get(str(quality or 'raw').lower(), 0), len(tiers) - 1)
    chosen = tiers[idx]
    res_id = str(chosen.get('id') or '1')
    bit_rate = int(chosen.get('bitRate') or 6400000)
    max_fps = int(chosen.get('frameRate') or 60)
    target_fps = min(int(fps or 30), max_fps)
    return res_id, bit_rate, target_fps


# ---------------------------------------------------------------------------
# TouchBuilder parser (shared logic with CloudWebDevice)
# ---------------------------------------------------------------------------

def _parse_touch_commands(commands: list[str]) -> list[tuple]:
    segments: list[tuple] = []
    batch: list[tuple] = []
    for raw in commands:
        parts = raw.strip().split()
        if not parts:
            continue
        op = parts[0]
        if op == 'c':
            if batch:
                segments.append(('batch', batch))
                batch = []
        elif op == 'w':
            if batch:
                segments.append(('batch', batch))
                batch = []
            ms = int(parts[1]) if len(parts) > 1 else 0
            if ms > 0:
                segments.append(('wait', ms))
        elif op in ('d', 'm') and len(parts) >= 4:
            batch.append((op, int(parts[1]), int(parts[2]), int(parts[3])))
        elif op == 'u' and len(parts) >= 2:
            batch.append(('u', int(parts[1]), 0, 0))
    if batch:
        segments.append(('batch', batch))
    return segments


# ---------------------------------------------------------------------------
# Background RTMP Video Receiver (OpenCV FFmpeg)
# ---------------------------------------------------------------------------

class _RtmpFrameReceiver:
    """
    Continuously drains Haima's live RTMP H.264 stream on a background daemon thread so
    `latest_frame()` always returns the freshest decoded 1280x720 RGB frame with minimal latency.
    """

    def __init__(self, video_url: str):
        self.video_url = video_url
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._frame_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._latest_rgb: np.ndarray | None = None
        self._latest_time = 0.0
        self._raw_size = (0, 0)
        self._frame_count = 0
        self._connected = False
        self._last_error = ''

    def start(self) -> None:
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run, name='BiliRtmpReceiver', daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=3.0)
        self._thread = None
        self._connected = False

    @property
    def is_connected(self) -> bool:
        return self._connected and not self._stop_event.is_set()

    @property
    def raw_size(self) -> tuple[int, int]:
        return self._raw_size

    @property
    def frame_count(self) -> int:
        return self._frame_count

    @property
    def last_error(self) -> str:
        return self._last_error

    def wait_for_frame(self, timeout: float = STREAM_WARMUP_TIMEOUT) -> np.ndarray | None:
        if self._frame_event.wait(timeout=timeout):
            return self.latest_frame()
        return None

    def latest_frame(self, max_age: float = 15.0) -> np.ndarray | None:
        with self._lock:
            if self._latest_rgb is None:
                return None
            if max_age > 0 and (time.monotonic() - self._latest_time) > max_age:
                return None
            return self._latest_rgb.copy()

    def _run(self) -> None:
        # Hint FFmpeg for low-latency live RTMP decoding
        os.environ.setdefault('OPENCV_FFMPEG_CAPTURE_OPTIONS', 'rtmp_live;live|fflags;nobuffer|flags;low_delay')
        backoff = 0.5
        while not self._stop_event.is_set():
            cap = None
            try:
                cap = cv2.VideoCapture(self.video_url, cv2.CAP_FFMPEG)
                if not cap.isOpened():
                    self._connected = False
                    self._last_error = 'cv2.VideoCapture failed to open RTMP stream'
                    self._stop_event.wait(backoff)
                    backoff = min(backoff * 1.5, 4.0)
                    continue
                try:
                    cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
                except Exception:
                    pass
                self._connected = True
                backoff = 0.5
                fail_streak = 0
                while not self._stop_event.is_set():
                    ok, bgr = cap.read()
                    if not ok or bgr is None or bgr.size == 0:
                        fail_streak += 1
                        if fail_streak >= 15:
                            self._last_error = 'RTMP stream read EOF/stalled'
                            break
                        self._stop_event.wait(0.05)
                        continue
                    fail_streak = 0
                    h, w = bgr.shape[:2]
                    if w < MIN_CLOUD_VIDEO_SIZE[0] or h < MIN_CLOUD_VIDEO_SIZE[1]:
                        continue
                    rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
                    if (w, h) != SCREEN_SIZE and abs((w / h) - (SCREEN_SIZE[0] / SCREEN_SIZE[1])) < 0.06:
                        interp = cv2.INTER_AREA if w > SCREEN_SIZE[0] else cv2.INTER_LINEAR
                        rgb = cv2.resize(rgb, SCREEN_SIZE, interpolation=interp)
                    with self._lock:
                        self._latest_rgb = rgb
                        self._latest_time = time.monotonic()
                        self._raw_size = (w, h)
                        self._frame_count += 1
                    self._frame_event.set()
            except Exception as e:
                self._last_error = f'{type(e).__name__}: {e}'
                logger.warning(f'BiliCloud RTMP receiver error: {self._last_error}')
            finally:
                self._connected = False
                if cap is not None:
                    try:
                        cap.release()
                    except Exception:
                        pass
            if not self._stop_event.is_set():
                self._stop_event.wait(backoff)
                backoff = min(backoff * 1.5, 4.0)


# ---------------------------------------------------------------------------
# APC Device Driver: BilibiliCloudDevice
# ---------------------------------------------------------------------------

class BilibiliCloudDevice(StuckAndClickMixin, DeviceBase):
    """
    Native protocol APC Device driver for Bilibili Cloud Gaming (《蓝色星原：旅谣》B服).

    Implements the full APC Device API (screenshot, multi-touch TouchBuilder, click/swipe/drag,
    IME text input, key_back, app_start/stop/is_running, stuck & click guards, idle exit)
    using Bilibili Cloud Game v2 + Haima HMCP RTMP/WebSocket directly without Android,
    emulator, or browser.
    """

    is_cloud_web = True
    provider = 'bilibili'
    target_url = 'bilibili://game_center/cloud_game_v2'
    package = BILI_FOREIGN_GAME_ID
    orientation = 0

    def __init__(self, config):
        super().__init__(config)
        self.detect_record = set()
        self.click_record = collections.deque(maxlen=30)
        self.stuck_timer = Timer(60, count=60).start()
        self.stuck_timer_long = Timer(300, count=300).start()

        self._profile_dir = cloud_profile_dir(config.config_name)
        self._browser_path = 'native-protocol'
        self.serial = f'bili_cloud:{config.config_name or "apc"}'

        self._session_lock = threading.Lock()
        self._stop_event = threading.Event()
        self._stream_ready_event = threading.Event()

        # Active session state
        self._bili_api: BiliCloudApiClient | None = None
        self._haima: HaimaSaasClient | None = None
        self._session_id = ''
        self._cid = ''
        self._bili_mid = ''
        self._bili_access_key = ''
        self._bili_buvid = ''
        self._last_app_mid = 0
        self._reset_cloud_sso_state()
        self._video_url = ''
        self._input_url = ''
        self._access_ws: _HaimaWS | None = None
        self._input_ws: _HaimaWS | None = None
        self._rtmp: _RtmpFrameReceiver | None = None
        self._access_thread: threading.Thread | None = None
        self._input_thread: threading.Thread | None = None
        self._hb_thread: threading.Thread | None = None

        self._running = False
        self._terminated_reason = ''
        self._queue_index = 0
        self._queue_eta = ''
        self._ime_open = False

        # Touch pointer tracking for Haima `mouse:` protocol
        self._touch_lock = threading.Lock()
        self._down_pointers: set[int] = set()
        self._last_points: dict[int, tuple[float, float, int]] = {}
        self._input_connect_ts = 0.0

        self._screen_size_checked = False
        self._screen_black_checked = False
        self._screenshot_interval = Timer(0.1)

        logger.attr('Platform', 'cloud_web (Bilibili native protocol)')
        logger.attr('CloudProvider', f'{self.provider} ({self.target_url})')
        logger.attr('ProfileDir', self._profile_dir)
        self.screenshot_interval_set()
        atexit.register(self._atexit_cleanup)

    @property
    def browser_path(self) -> str:
        return self._browser_path

    @property
    def profile_dir(self) -> str:
        return self._profile_dir

    @cached_property
    def touch(self) -> TouchBuilder:
        return TouchBuilder(self)

    def _atexit_cleanup(self) -> None:
        try:
            if self._running or self._session_id or self._cid:
                self._close_session(reason='PROCESS_EXIT')
        except Exception:
            pass

    def _is_task_switched(self) -> bool:
        fn = getattr(self.config, 'task_switched', None)
        if callable(fn):
            try:
                return bool(fn())
            except Exception:
                return False
        return False

    # ------------------------------------------------------------------
    # App / Cloud Session lifecycle
    # ------------------------------------------------------------------

    def app_process_alive(self) -> bool:
        return bool(self._running and not self._terminated_reason and self._rtmp is not None)

    def app_is_running(self) -> bool:
        if not self.app_process_alive():
            return False
        return self._rtmp is not None and (self._rtmp.is_connected or self._rtmp.latest_frame(max_age=10.0) is not None)

    def get_cloud_status(self) -> dict:
        w, h = self._rtmp.raw_size if self._rtmp is not None else (0, 0)
        has_video = bool(
            self._rtmp is not None
            and self._rtmp.latest_frame(max_age=15.0) is not None
            and w >= MIN_CLOUD_VIDEO_SIZE[0]
            and h >= MIN_CLOUD_VIDEO_SIZE[1]
        )
        state = 'connected' if has_video else (
            f'queue:{self._queue_index}' if self._queue_index > 0 else (
                'terminated' if self._terminated_reason else ('connecting' if self._running else 'stopped')
            )
        )
        return {
            'provider': self.provider,
            'hasVideo': has_video,
            'videoWidth': w,
            'videoHeight': h,
            'connectionState': state,
            'cid': self._cid,
            'queueIndex': self._queue_index,
            'queueEta': self._queue_eta,
            'terminatedReason': self._terminated_reason,
        }

    def _reset_cloud_sso_state(self) -> None:
        self._cloud_aes_key = ''
        self._cloud_login_sent = False
        self._rsa_key_mid = ''
        self._rsa_key_acked = False
        self._rsa_key_sent_ts = 0.0
        self._pending_cloud_login = False
        self._cloud_sdk_bind_count = 0
        self._cloud_sdk_first_bind_ts = 0.0
        self._cloud_sdk_first_init_ts = 0.0
        self._stream_live_ts = 0.0
        self._cloud_sso_confirmed = False

    def _sleep_interruptible(self, seconds: float) -> None:
        deadline = time.monotonic() + max(0.0, seconds)
        while True:
            if self._is_task_switched():
                raise GameNotRunningError('Bilibili Cloud start cancelled by task switch')
            rem = deadline - time.monotonic()
            if rem <= 0:
                return
            time.sleep(min(0.25, rem))

    def _wait_for_cloud_sso(self) -> tuple[bool, str]:
        """Wait for Bilibili Cloud SDK SSO confirmation, failing fast on unhealthy Haima sessions."""
        start_ts = self._stream_live_ts or time.monotonic()
        while True:
            if self._cloud_sso_confirmed:
                return True, 'confirmed'
            if self._terminated_reason:
                return False, f'terminated: {self._terminated_reason}'
            if self._is_task_switched():
                raise GameNotRunningError('Bilibili Cloud start cancelled by task switch')
            now = time.monotonic()
            if self._cloud_sdk_first_init_ts and (now - self._cloud_sdk_first_init_ts >= CLOUD_SSO_INIT_TIMEOUT):
                return False, f'init_unanswered_{now - self._cloud_sdk_first_init_ts:.1f}s'
            if (
                self._cloud_sdk_first_bind_ts
                and self._cloud_sdk_bind_count == 1
                and not self._cloud_sdk_first_init_ts
                and (now - self._cloud_sdk_first_bind_ts >= CLOUD_SSO_SINGLE_BIND_TIMEOUT)
            ):
                return False, f'single_bind_no_init_{now - self._cloud_sdk_first_bind_ts:.1f}s'
            if not self._cloud_sdk_first_bind_ts and (now - start_ts >= CLOUD_SSO_NO_BIND_TIMEOUT):
                return False, f'no_sdk_bind_{now - start_ts:.1f}s'
            if now - start_ts >= CLOUD_SSO_TOTAL_TIMEOUT:
                return False, f'sso_timeout_{now - start_ts:.1f}s'
            time.sleep(0.25)

    def app_start(self, verify_sso: bool = True) -> None:
        logger.hr('Bilibili Cloud start', level=2)
        if self.app_is_running():
            logger.info('Bilibili Cloud session already active')
            return

        tok = load_bili_token(self.config.config_name)
        if tok is None:
            raise NeedPlayerError(
                'cloud_login', '未找到 B 站云游戏登录凭证，请先在「云游戏」页面使用哔哩哔哩 App 扫码登录')

        api = BiliCloudApiClient(tok['mid'], tok['access_token'])
        # Check balance & VIP status to pick the right channel priority (1 for 畅玩卡, 0 for normal)
        bal = api.get_balance()
        meta = sync_bili_session_meta(self.config.config_name, tok['mid'], bal)
        priority = 1 if meta.get('unlimited_card') else 0

        max_attempts = CLOUD_SSO_MAX_ATTEMPTS if verify_sso else 1
        last_reason = ''
        for attempt in range(1, max_attempts + 1):
            self._app_start_once(api, tok, bal, priority)
            if not verify_sso:
                return
            ok, reason = self._wait_for_cloud_sso()
            if ok:
                self.stuck_record_clear()
                self.click_record_clear()
                logger.info(f'Bilibili Cloud SSO verified on cid={self._cid} (attempt {attempt}/{max_attempts})')
                return
            last_reason = reason
            logger.warning(
                f'Bilibili Cloud SDK SSO channel unhealthy on cid={self._cid} '
                f'(bind_count={self._cloud_sdk_bind_count}, init_seen={bool(self._cloud_sdk_first_init_ts)}, '
                f'reason={reason}); cycling to a fresh cloud instance ({attempt}/{max_attempts})'
            )
            self._close_session(reason='SSO_CHANNEL_UNHEALTHY')
            if attempt < max_attempts:
                self._sleep_interruptible(2.0)

        raise GameNotRunningError(f'Bilibili Cloud SDK SSO failed after {max_attempts} attempts ({last_reason})')

    def _app_start_once(self, api: BiliCloudApiClient, tok: dict, bal: dict, priority: int) -> None:
        self._close_session(reason='RESTART')
        self._stop_event.clear()
        self._stream_ready_event.clear()
        self._terminated_reason = ''
        self._queue_index = 0
        self._queue_eta = ''
        self._screen_size_checked = False
        self._screen_black_checked = False

        self._bili_api = api
        self._bili_mid = str(tok['mid'])
        self._bili_access_key = str(tok['access_token'])
        self._bili_buvid = api.buvid
        self._reset_cloud_sso_state()

        try:
            acq = api.acquire(priority=priority, kick_enabled=True)
            self._session_id = str(acq.get('session_id') or '')
            if not self._session_id:
                raise RuntimeError('Bilibili acquire returned empty session_id')
            if acq.get('buvid'):
                self._bili_buvid = str(acq['buvid'])

            # Handle Bilibili-side queue if schedule_status == QUEUEING
            q_deadline = time.monotonic() + QUEUE_WAIT_TIMEOUT
            while acq.get('schedule_status') == 'QUEUEING':
                if self._is_task_switched():
                    raise GameNotRunningError('Bilibili Cloud start cancelled while queueing')
                if time.monotonic() > q_deadline:
                    raise GameNotRunningError('Bilibili Cloud queue timed out')
                qstate = acq.get('queue_state') or {}
                logger.info(f'Bilibili Cloud queueing: {qstate}')
                time.sleep(3.0)
                acq = api.queue_status(self._session_id)

            if acq.get('schedule_status') not in (None, '', 'SUCCESS'):
                raise RuntimeError(f'Bilibili Cloud schedule_status={acq.get("schedule_status")}')

            user_token = str(acq.get('access_token') or '')
            pkg_name = str(acq.get('foreign_game_id') or BILI_FOREIGN_GAME_ID)
            self.package = pkg_name
            cred = acq.get('credentials') or {}
            ak_id = str(cred.get('access_key_id') or '')
            ak_sec_hex = str(cred.get('access_sec_key') or '')
            if not (user_token and ak_id and ak_sec_hex):
                raise RuntimeError('Bilibili acquire missing Haima credentials or access_token')

            free_sec = int(acq.get('account_balance_seconds') or acq.get('free_seconds') or 7200)
            sync_bili_session_meta(self.config.config_name, tok['mid'], bal, free_seconds=free_sec)
            ak_plain = decrypt_bili_access_sec_key(ak_sec_hex)
            c_token = generate_haima_ctoken(pkg_name, tok['mid'], user_token, ak_id, BILI_CHANNEL_ID, ak_plain)

            # Initialize Haima HMCP SaaS
            haima = HaimaSaasClient(access_key_id=ak_id, channel_id=BILI_CHANNEL_ID)
            self._haima = haima
            did = haima.get_device_id()
            cfg = haima.get_configure(pkg_name, stream_type='RTMP')
            quality = str(getattr(self.config, 'CloudGame_Quality', 'raw') or 'raw')
            fps = int(getattr(self.config, 'CloudGame_Fps', '30') or 30)
            res_id, bit_rate, target_fps = _select_haima_resolution(cfg, quality=quality, fps=fps)

            svc = None
            for archive_try in range(HAIMA_ARCHIVE_MAX_RETRIES + 1):
                try:
                    svc = haima.get_cloud_service_v2(
                        pkg_name=pkg_name,
                        user_id=tok['mid'],
                        user_token=user_token,
                        c_token=c_token,
                        playing_time_ms=max(free_sec, 600) * 1000,
                        priority=100 if priority == 0 else 200,
                        resolution_id=res_id,
                        bit_rate=bit_rate,
                        frame_rate=target_fps,
                        stream_type='RTMP',
                    )
                    break
                except RuntimeError as e:
                    if 'code=2007' in str(e) and archive_try < HAIMA_ARCHIVE_MAX_RETRIES:
                        logger.info(
                            f'Haima previous cloud session archive still finalizing (code=2007), '
                            f'retrying in {HAIMA_ARCHIVE_RETRY_INTERVAL:.0f}s '
                            f'({archive_try + 1}/{HAIMA_ARCHIVE_MAX_RETRIES})...'
                        )
                        self._sleep_interruptible(HAIMA_ARCHIVE_RETRY_INTERVAL)
                        continue
                    raise
            self._cid = haima.cid
            hm_sign = str(svc.get('sign') or '')
            msg_info = svc.get('msgServInfo') or {}
            ws_urls = list(msg_info.get('socketUrlList') or [])
            if msg_info.get('socketUrl') and msg_info['socketUrl'] not in ws_urls:
                ws_urls.insert(0, msg_info['socketUrl'])
            if not ws_urls:
                raise RuntimeError('Haima getCloudServiceV2 missing msgServInfo.socketUrl')

            uid_b64 = base64.b64encode(tok['mid'].encode('utf-8')).decode('ascii')
            qs = (
                f'userId={urllib.parse.quote(uid_b64)}'
                f'&cid={self._cid}&did={did}&appId={ak_id}'
                f'&sign={urllib.parse.quote(hm_sign)}&cli={HAIMA_CLI_PARAM}'
            )
            access_ws = None
            last_ws_err = None
            for base in ws_urls:
                try:
                    access_ws = _HaimaWS(f'{base}/websocket?{qs}', timeout=15.0)
                    break
                except Exception as e:
                    last_ws_err = e
                    logger.warning(f'Haima Access WS connect failed ({base}): {e}')
            if access_ws is None:
                raise RuntimeError(f'Failed to connect Haima Access WS: {last_ws_err}')

            self._access_ws = access_ws
            self._running = True
            self._access_thread = threading.Thread(target=self._access_ws_loop, name='BiliAccessWS', daemon=True)
            self._access_thread.start()

            logger.info(f'Bilibili Cloud cid={self._cid} waiting for Haima stream URL (queue)...')
            deadline = time.monotonic() + QUEUE_WAIT_TIMEOUT
            while not self._stream_ready_event.is_set():
                if self._terminated_reason:
                    raise session_terminated('Haima session terminated while waiting', self._terminated_reason)
                if self._is_task_switched():
                    raise GameNotRunningError('Bilibili Cloud start cancelled by task switch')
                if time.monotonic() > deadline:
                    raise GameNotRunningError('Timed out waiting for Haima cloud instance queue')
                self._stream_ready_event.wait(timeout=1.0)

            # Notify Bilibili that we entered the cloud game instance
            try:
                api.enter(self._session_id, self._cid)
            except Exception as e:
                logger.warning(f'Bilibili v2/game/enter failed (continuing): {e}')

            # Connect Instance Input WS & start RTMP frame grabber + Bilibili heartbeat
            self._connect_input_ws()
            self._rtmp = _RtmpFrameReceiver(self._video_url)
            self._rtmp.start()
            self._hb_thread = threading.Thread(target=self._bili_heartbeat_loop, name='BiliHeartbeat', daemon=True)
            self._hb_thread.start()

            frame = self._rtmp.wait_for_frame(timeout=STREAM_WARMUP_TIMEOUT)
            if frame is None:
                raise GameNotRunningError(
                    f'Bilibili Cloud RTMP stream did not produce a frame within {STREAM_WARMUP_TIMEOUT}s '
                    f'(err={self._rtmp.last_error})'
                )

            self._stream_live_ts = time.monotonic()
            logger.info(
                f'Bilibili Cloud stream live: cid={self._cid}, '
                f'raw={self._rtmp.raw_size[0]}x{self._rtmp.raw_size[1]} -> {SCREEN_SIZE[0]}x{SCREEN_SIZE[1]}'
            )
            self.stuck_record_clear()
            self.click_record_clear()
        except Exception:
            self._close_session(reason='START_FAILED')
            raise

    def app_stop(self) -> None:
        logger.info('Stopping Bilibili Cloud session...')
        self._close_session(reason='USER_EXIT')
        self.stuck_record_clear()
        self.click_record_clear()

    def _close_session(self, reason: str = 'USER_EXIT') -> None:
        with self._session_lock:
            self._running = False
            self._stop_event.set()
            self._stream_ready_event.set()

            # Release active touches cleanly before closing input socket
            try:
                self.maatouch_release()
            except Exception:
                pass

            if self._rtmp is not None:
                self._rtmp.stop()
                self._rtmp = None
            if self._input_ws is not None:
                self._input_ws.close()
                self._input_ws = None
            if self._access_ws is not None:
                self._access_ws.close()
                self._access_ws = None

            haima = self._haima
            self._haima = None
            cid = self._cid
            self._cid = ''
            if haima is not None and cid:
                try:
                    haima.stop_cloud_service()
                except Exception as e:
                    logger.warning(f'Haima stopCloudService failed: {e}')

            api = self._bili_api
            sid = self._session_id
            self._session_id = ''
            if api is not None and sid:
                try:
                    api.exit(sid, cid, reason=reason)
                except Exception as e:
                    logger.warning(f'Bilibili v2/game/exit failed: {e}')

            self._video_url = ''
            self._reset_cloud_sso_state()
            self._input_url = ''
            self._ime_open = False
            with self._touch_lock:
                self._down_pointers.clear()
                self._last_points.clear()

    def on_idle(self) -> None:
        self.maatouch_release()
        if getattr(self.config, 'CloudGame_IdleExit', True) and self.app_process_alive():
            logger.info('Bilibili Cloud idle: closing cloud session to save cloud time')
            self.app_stop()
        super().on_idle()

    def release_during_wait(self) -> None:
        self.maatouch_release()

    def reconnect(self) -> None:
        if self.app_is_running():
            self.recover_input_stream()
        else:
            self.app_stop()
            self.app_start()

    # ------------------------------------------------------------------
    # Background loops (Access WS, Input WS, Bilibili Heartbeat)
    # ------------------------------------------------------------------

    def _flush_cloud_sdk_timers(self) -> None:
        now = time.monotonic()
        if (
            self._pending_cloud_login
            and self._rsa_key_sent_ts
            and (now - self._rsa_key_sent_ts >= 0.5)
        ):
            self._pending_cloud_login = False
            self._rsa_key_acked = True
            self._send_cloud_login_token()

    def _access_ws_loop(self) -> None:
        ws = self._access_ws
        if ws is None:
            return
        last_ping = time.monotonic()
        last_log_q = -1
        seen_app_mids: set[tuple[str, str]] = set()
        while not self._stop_event.is_set() and ws.is_open:
            now = time.monotonic()
            if now - last_ping >= 10.0:
                try:
                    ws.send_ping()
                except Exception as e:
                    logger.warning(f'Haima Access WS ping failed: {e}')
                    if not self._stop_event.is_set():
                        self._terminated_reason = self._terminated_reason or f'Access WebSocket ping failed: {e}'
                        self._stream_ready_event.set()
                    break
                last_ping = now
            self._flush_cloud_sdk_timers()
            msg = ws.recv_text(timeout=0.5 if self._pending_cloud_login else 2.0)
            if msg is None:
                if not self._stop_event.is_set():
                    self._terminated_reason = self._terminated_reason or 'Access WebSocket closed by server'
                    self._stream_ready_event.set()
                break
            if not msg:
                self._flush_cloud_sdk_timers()
                continue
            try:
                env = json.loads(msg)
                if not isinstance(env, dict):
                    continue
                if env.get('status') == 'MSG_SDK_WS_CONNECTED_BIND':
                    self._cloud_sdk_bind_count += 1
                    if not self._cloud_sdk_first_bind_ts:
                        self._cloud_sdk_first_bind_ts = time.monotonic()
                    logger.info(f'Bilibili Cloud SDK channel bound (#{self._cloud_sdk_bind_count})')
                    continue
                payload_raw = env.get('payload')
                if not payload_raw:
                    continue
                payload = json.loads(payload_raw) if isinstance(payload_raw, str) else payload_raw
                if not isinstance(payload, dict):
                    continue
                msg_type = int(env.get('type') or 0)
                if msg_type == HAIMA_MSG_TYPE_PAY:
                    ack_val = int(env.get('ack') or 0)
                    if ack_val == 0:
                        self._send_access_app_ack(env)
                        mid_in = str(env.get('mid') or '')
                        mtype = str(payload.get('type') or '')
                        dedup_key = (mid_in, mtype)
                        if mid_in and dedup_key in seen_app_mids:
                            continue
                        if mid_in:
                            seen_app_mids.add(dedup_key)
                        self._handle_cloud_app_message(payload, wait_rsa_ack=True)
                    elif ack_val == 1:
                        if self._rsa_key_mid and env.get('mid') == self._rsa_key_mid:
                            self._rsa_key_acked = True
                            if self._pending_cloud_login:
                                self._pending_cloud_login = False
                                self._send_cloud_login_token()
                    continue
                op = int(payload.get('operation') or 0)
                data = payload.get('data') or {}
                if op == HAIMA_OP_QUEUE and isinstance(data, dict):
                    idx = int(data.get('index') or 0)
                    eta = str(data.get('timeStr') or '')
                    self._queue_index = idx
                    self._queue_eta = eta
                    if idx != last_log_q:
                        logger.info(f'Bilibili Cloud queue position: {idx} (ETA {eta})')
                        last_log_q = idx
                elif op in (HAIMA_OP_STREAM_URL, HAIMA_OP_STREAM_URL_ALT) and isinstance(data, dict):
                    vurl = str(data.get('videoUrl') or '')
                    iurl = str(data.get('inputUrl') or '')
                    if vurl:
                        self._video_url = vurl
                    if iurl:
                        self._input_url = iurl
                    if self._video_url:
                        self._queue_index = 0
                        self._queue_eta = ''
                        self._stream_ready_event.set()
                elif op in (HAIMA_OP_ERROR, HAIMA_OP_GAME_OVER, HAIMA_OP_PAUSED, HAIMA_OP_NO_INPUT_TIMEOUT):
                    err_msg = str(payload.get('errorMsg') or payload.get('msg') or f'operation={op}')
                    logger.warning(f'Haima Access WS terminated session: op={op} {err_msg}')
                    self._terminated_reason = err_msg
                    self._stream_ready_event.set()
                    break
                elif op == HAIMA_OP_PAUSE_SOON:
                    logger.warning(f'Haima Access WS warning: session pausing soon ({payload.get("msg")})')
            except Exception as e:
                logger.warning(f'Haima Access WS parse error: {e}')

    def _send_access_app_message(self, payload_obj: dict) -> str:
        ws = self._access_ws
        if ws is None or not ws.is_open or not self._cid:
            return ''
        now_ms = int(time.time() * 1000)
        self._last_app_mid = max(now_ms, self._last_app_mid + 1)
        mid = f'A{self._last_app_mid}'
        envelope = {
            'from': self._cid,
            'to': f'm_{self._cid}',
            'payload': json.dumps(payload_obj, separators=(',', ':'), ensure_ascii=False),
            'mid': mid,
            'uid': self._bili_mid,
            'ack': 0,
            'type': HAIMA_MSG_TYPE_PAY,
        }
        try:
            ws.send_text(json.dumps(envelope, separators=(',', ':'), ensure_ascii=False))
            return mid
        except Exception as e:
            logger.warning(f'Haima Access WS send app message failed: {e}')
            return ''

    def _send_access_app_ack(self, env: dict) -> None:
        ws = self._access_ws
        if ws is None or not ws.is_open or not self._cid:
            return
        ack_env = {
            'from': self._cid,
            'to': str(env.get('from') or f'm_{self._cid}'),
            'payload': env.get('payload', ''),
            'mid': str(env.get('mid') or ''),
            'uid': self._bili_mid,
            'ack': 1,
            'type': int(env.get('type') or HAIMA_MSG_TYPE_PAY),
        }
        try:
            ws.send_text(json.dumps(ack_env, separators=(',', ':'), ensure_ascii=False))
        except Exception as e:
            logger.warning(f'Haima Access WS send ack failed: {e}')

    def _send_cloud_login_token(self) -> None:
        if not self._bili_access_key:
            return
        self._send_access_app_message(
            {
                'type': 'login',
                'bilibili_gamecenter_yyx_access_key': self._bili_access_key,
                'buvid': self._bili_buvid,
                'bilibili_gamecenter_yyx_enable_pay': '0',
            }
        )
        if not self._cloud_login_sent:
            self._cloud_login_sent = True
            logger.info('Bilibili Cloud SDK initLogin -> SSO login token sent')

    def _handle_cloud_app_message(self, payload: dict, wait_rsa_ack: bool = False) -> None:
        """
        Handle Bilibili Cloud Game SDK (`HmyLandActivity`) channel messages from the cloud Android instance:
        - `init`: reply with RSA-encrypted 16-char AES session key (`rsa_key`).
        - `initLogin`: reply with user's Bilibili `access_key` + `buvid` (`login`) for automatic B服 SSO.
        - `pay`: intentionally ignored (automation never performs payment).
        """
        mtype = str(payload.get('type') or '')
        if mtype == 'init':
            if not self._cloud_sdk_first_init_ts:
                self._cloud_sdk_first_init_ts = time.monotonic()
            if not self._cloud_aes_key:
                alphabet = 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789'
                self._cloud_aes_key = ''.join(random.choices(alphabet, k=16))
            enc_key = rsa_pkcs1_v15_encrypt_b64(self._cloud_aes_key)
            mid = self._send_access_app_message({'type': 'rsa_key', 'data': enc_key})
            self._rsa_key_mid = mid
            self._rsa_key_acked = False
            self._rsa_key_sent_ts = time.monotonic()
            logger.info('Bilibili Cloud SDK init -> rsa_key handshake sent')
        elif mtype == 'initLogin':
            if not self._bili_access_key:
                return
            if wait_rsa_ack and self._rsa_key_mid and not self._rsa_key_acked:
                self._pending_cloud_login = True
            else:
                self._send_cloud_login_token()
        elif mtype == 'login':
            self._cloud_sso_confirmed = True
            self._pending_cloud_login = False
            logger.info('Bilibili Cloud SDK confirmed SSO login')
        elif mtype not in ('pay', ''):
            logger.info(f'Bilibili Cloud SDK unhandled message type={mtype!r}')

    def _connect_input_ws(self) -> None:
        if not self._input_url:
            return
        if self._input_ws is not None:
            self._input_ws.close()
        self._input_ws = _HaimaWS(self._input_url, timeout=15.0)
        self._input_connect_ts = time.monotonic()
        self._input_thread = threading.Thread(target=self._input_ws_loop, name='BiliInputWS', daemon=True)
        self._input_thread.start()

    def _input_ws_loop(self) -> None:
        ws = self._input_ws
        if ws is None:
            return
        last_ping = 0.0
        while not self._stop_event.is_set() and ws.is_open:
            now = time.monotonic()
            if now - last_ping >= 15.0:
                try:
                    ws.send_text(f'ping2:{int(time.time() * 1000)}')
                except Exception:
                    break
                last_ping = now
            msg = ws.recv_text(timeout=2.0)
            if msg is None:
                break
            if not msg:
                continue
            if msg.startswith(('IME:StartIM', 'IME:StartLocalIM', 'startIM', 'startLocalIM')):
                self._ime_open = True
            elif msg.startswith(
                    ('IME:StopIM', 'IME:StopLocalIM', 'IME:HideIM', 'IME:CloseIM', 'stopIM', 'stopLocalIM')):
                self._ime_open = False

    def _bili_heartbeat_loop(self) -> None:
        while not self._stop_event.wait(30.0):
            api = self._bili_api
            sid = self._session_id
            if api is None or not sid:
                break
            try:
                res = api.heartbeat(sid)
                if res.get('code') not in (0, None):
                    logger.warning(f'Bilibili Cloud heartbeat warning: code={res.get("code")} msg={res.get("message")}')
            except Exception as e:
                logger.warning(f'Bilibili Cloud heartbeat error: {e}')

    # ------------------------------------------------------------------
    # Screenshot interface
    # ------------------------------------------------------------------

    def screenshot_method(self) -> np.ndarray:
        if self._terminated_reason:
            raise session_terminated('Bilibili Cloud session terminated', self._terminated_reason)
        if not self.app_process_alive() or self._rtmp is None:
            raise GameNotRunningError('Bilibili Cloud game is not running')

        frame = self._rtmp.latest_frame(max_age=15.0)
        if frame is not None:
            return frame

        logger.warning('Bilibili Cloud RTMP frame temporarily unavailable, waiting up to 15s...')
        frame = self._rtmp.wait_for_frame(timeout=15.0)
        if frame is not None:
            return frame
        raise GameNotRunningError(f'Bilibili Cloud video frame unavailable ({self._rtmp.last_error})')

    def screenshot(self) -> np.ndarray:
        self.stuck_record_check()
        self._screenshot_interval.wait()
        self._screenshot_interval.reset()

        image = None
        for _ in range(2):
            image = self.screenshot_method()
            if self.check_screen_size(image) and self.check_screen_black(image):
                break

        self.image = image
        self._image_time = time.time()
        self._on_new_screenshot()
        self.screenshot_deque_append(image)
        self.backend_send_preview()
        return self.image

    def screenshot_interval_set(self, interval=None):
        if interval is None:
            origin = self.config.Optimization_ScreenshotInterval
            interval = limit_in(origin, 0.1, 0.3)
            if interval != origin:
                logger.warning(f'Optimization.ScreenshotInterval {origin} is revised to {interval}')
                self.config.Optimization_ScreenshotInterval = interval
        elif interval == 'combat':
            origin = self.config.Optimization_CombatScreenshotInterval
            interval = limit_in(origin, 0.3, 1.0)
            if interval != origin:
                logger.warning(f'Optimization.CombatScreenshotInterval {origin} is revised to {interval}')
                self.config.Optimization_CombatScreenshotInterval = interval
        elif isinstance(interval, (int, float)):
            pass
        else:
            logger.warning(f'Unknown screenshot interval: {interval}')
            raise ValueError(f'Unknown screenshot interval: {interval}')

        if interval != self._screenshot_interval.limit:
            logger.info(f'Screenshot interval set to {interval}s')
            self._screenshot_interval.limit = interval

    def check_screen_size(self, image) -> bool:
        if self._screen_size_checked:
            return True
        height, width = image.shape[:2]
        logger.attr('Screen_size', f'{width}x{height}')
        if (width, height) == SCREEN_SIZE:
            self._screen_size_checked = True
            return True
        if width < MIN_CLOUD_VIDEO_SIZE[0] or height < MIN_CLOUD_VIDEO_SIZE[1]:
            logger.warning(f'Bilibili Cloud transient placeholder frame ({width}x{height}), retrying')
            return False
        logger.critical(
            f'Bilibili Cloud resolution mismatch: {width}x{height}, expected {SCREEN_SIZE[0]}x{SCREEN_SIZE[1]}'
        )
        raise NeedPlayerError('resolution', f'Bilibili Cloud resolution mismatch: {width}x{height}')

    def check_screen_black(self, image) -> bool:
        if self._screen_black_checked:
            return True
        color = cv2.mean(image)[:3]
        if sum(color) < 1:
            logger.warning('Received a pure black screenshot from Bilibili Cloud')
            self._screen_black_checked = True
            return False
        self._screen_black_checked = True
        return True

    # ------------------------------------------------------------------
    # Touch / Control / Input interface (Haima Instance Input WS)
    # ------------------------------------------------------------------

    def _send_input(self, text: str) -> bool:
        ws = self._input_ws
        if ws is None or not ws.is_open:
            return False
        try:
            ws.send_text(text)
            return True
        except Exception as e:
            logger.warning(f'Bilibili Cloud input send failed: {e}')
            return False

    def _format_haima_touch(self, action: int, pointer_id: int, x: int, y: int) -> str:
        """
        Format Haima `AbsIjkVideoView.buildEventContent` v2 touch packet:
        `mouse:<action>:<x:.4f>,<y:.4f>,<ts>:<lx:.4f>,<ly:.4f>,<lts>:<pid>:<down_pids>:0`
        where action: 1=DOWN, 2=UP, 3=MOVE.
        """
        nx = max(0.0, min(1.0, float(x) / float(SCREEN_SIZE[0])))
        ny = max(0.0, min(1.0, float(y) / float(SCREEN_SIZE[1])))
        ts = (
            int((time.monotonic() - self._input_connect_ts) * 1000)
            if self._input_connect_ts
            else int(time.time() * 1000)
        )

        with self._touch_lock:
            if action == 1:
                lx, ly, lts = 0.0, 0.0, 0
                self._down_pointers.add(pointer_id)
            else:
                lx, ly, lts = self._last_points.get(pointer_id, (nx, ny, ts))
                if action == 2:
                    self._down_pointers.discard(pointer_id)
            self._last_points[pointer_id] = (nx, ny, ts)
            down_str = ','.join(str(p) for p in sorted(self._down_pointers)) if self._down_pointers else '-1'

        return f'mouse:{action}:{nx:.4f},{ny:.4f},{ts}:{lx:.4f},{ly:.4f},{lts}:{pointer_id}:{down_str}:0'

    def touch_send(self, builder: TouchBuilder) -> None:
        segments = _parse_touch_commands(builder.commands)
        builder.clear()
        if not segments:
            return
        for kind, payload in segments:
            if kind == 'batch':
                for op, cid, x, y in payload:
                    if op == 'd':
                        self._send_input(self._format_haima_touch(1, cid, x, y))
                    elif op == 'm':
                        self._send_input(self._format_haima_touch(3, cid, x, y))
                    elif op == 'u':
                        # Use last known coordinates for pointer up
                        with self._touch_lock:
                            lx, ly, _ = self._last_points.get(cid, (0.5, 0.5, 0))
                        ux = int(round(lx * SCREEN_SIZE[0]))
                        uy = int(round(ly * SCREEN_SIZE[1]))
                        self._send_input(self._format_haima_touch(2, cid, ux, uy))
            elif kind == 'wait':
                time.sleep(payload / 1000.0)

    def maatouch_send(self, builder: TouchBuilder) -> None:
        self.touch_send(builder)

    def maatouch_release(self) -> None:
        with self._touch_lock:
            active = list(self._down_pointers)
            pts = dict(self._last_points)
        for pid in active:
            lx, ly, _ = pts.get(pid, (0.5, 0.5, 0))
            ux = int(round(lx * SCREEN_SIZE[0]))
            uy = int(round(ly * SCREEN_SIZE[1]))
            self._send_input(self._format_haima_touch(2, pid, ux, uy))

    def recover_input_stream(self) -> str:
        """Reconnect Instance Input WS when the cloud container stops responding to touch."""
        if not self._input_url:
            return 'no_input_url'
        try:
            self._ime_open = False
            self.maatouch_release()
            self._connect_input_ws()
            logger.info('Bilibili Cloud reconnected input WebSocket')
            return 'reconnected'
        except Exception as e:
            logger.warning(f'Bilibili Cloud recover_input_stream failed: {e}')
            return 'error'

    def click(self, button, control_check=True) -> None:
        button = get_button(button)
        if control_check:
            self.handle_control_check(button)
        x, y = random_rectangle_point(button.button)
        x, y = ensure_int(x, y)
        logger.info('Click %s @ %s' % (point2str(x, y), button))
        builder = self.touch
        builder.down(x, y).commit().wait(50).up().commit()
        builder.send()

    def multi_click(self, button, n, interval=(0.1, 0.2)) -> None:
        button = get_button(button)
        self.handle_control_check(button)
        click_timer = Timer(0.1)
        for _ in range(n):
            remain = ensure_time(interval) - click_timer.current_time()
            if remain > 0:
                time.sleep(remain)
            click_timer.reset()
            self.click(button, control_check=False)

    def long_click(self, button, duration=(1, 1.2)) -> None:
        button = get_button(button)
        self.handle_control_check(button)
        x, y = random_rectangle_point(button.button)
        x, y = ensure_int(x, y)
        duration = ensure_time(duration)
        logger.info('Click %s @ %s %ss' % (point2str(x, y), button, duration))
        builder = self.touch
        builder.down(x, y).commit().wait(int(duration * 1000)).up().commit()
        builder.send()

    def swipe_timed(self, p1, p2, duration: float = 0.2) -> None:
        p1 = ensure_int(*p1)
        p2 = ensure_int(*p2)
        duration = max(float(duration), 0.05)
        steps = max(int(duration / 0.016), 4)
        step_ms = max(int(round(duration * 1000 / steps)), 8)
        builder = self.touch
        builder.down(*p1).commit().wait(step_ms)
        for i in range(1, steps + 1):
            nx = int(round(p1[0] + (p2[0] - p1[0]) * i / steps))
            ny = int(round(p1[1] + (p2[1] - p1[1]) * i / steps))
            builder.move(nx, ny).commit().wait(step_ms)
        builder.up().commit()
        builder.send()

    def swipe_adb(self, p1, p2, duration: float = 0.2) -> None:
        self.swipe_timed(p1, p2, duration)

    def swipe(self, p1, p2, duration=(0.1, 0.2), name='SWIPE', distance_check=True) -> None:
        self.handle_control_check(name)
        p1, p2 = ensure_int(*p1), ensure_int(*p2)
        duration = ensure_time(duration)
        logger.info('Swipe %s -> %s, %s' % (point2str(*p1), point2str(*p2), duration))
        if distance_check and np.linalg.norm(np.subtract(p1, p2)) < 10:
            logger.info('Swipe distance < 10px, dropped')
            return
        points = insert_swipe(p0=p1, p3=p2)
        builder = self.touch
        builder.down(*points[0]).commit().wait(10)
        for point in points[1:]:
            builder.move(*point).commit().wait(10)
        builder.up().commit()
        builder.send()

    def swipe_vector(
        self,
        vector,
        box=(123, 159, 1175, 628),
        random_range=(0, 0, 0, 0),
        padding=15,
        duration=(0.1, 0.2),
        name='SWIPE',
        distance_check=True,
    ) -> None:
        vector = np.array(vector)
        vector += random_rectangle_point(random_range)
        box = np.array(box) + np.append(np.abs(vector) + padding, -np.abs(vector) - padding) / 2
        box = box.astype(int)
        if box[2] <= box[0]:
            box[0] = box[2] = (box[0] + box[2]) // 2
        if box[3] <= box[1]:
            box[1] = box[3] = (box[1] + box[3]) // 2
        center = np.array(random_rectangle_point(box))
        start_point = center - vector / 2
        end_point = start_point + vector
        self.swipe(start_point, end_point, duration=duration, name=name, distance_check=distance_check)

    def drag(self, p1, p2, point_random=(-10, -10, 10, 10), name='DRAG', slow=False) -> None:
        self.handle_control_check(name)
        p1, p2 = ensure_int(*p1), ensure_int(*p2)
        logger.info('Drag %s -> %s' % (point2str(*p1), point2str(*p2)))
        p1_r = np.array(p1) - random_rectangle_point(point_random)
        p2_r = np.array(p2) - random_rectangle_point(point_random)
        points = insert_swipe(p0=p1_r, p3=p2_r, speed=20)
        wait = drag_wait(points, slow=slow)
        builder = self.touch
        builder.down(*points[0]).commit().wait(wait)
        for point in points[1:]:
            builder.move(*point).commit().wait(wait)
        builder.move(*p2_r).commit().wait(140)
        builder.move(*p2_r).commit().wait(140)
        builder.up().commit()
        builder.send()

    def is_ime_shown(self) -> bool:
        return bool(self._ime_open)

    def input_text(self, text, name='INPUT_TEXT', clear=True) -> None:
        self.handle_control_check(name)
        s = str(text or '')
        logger.info(f'Input text (BilibiliCloud): {s}')
        if clear:
            for _ in range(24):
                self._send_input(f'keyDown:{HAIMA_KEY_BACKSPACE}')
                self._send_input(f'keyUp:{HAIMA_KEY_BACKSPACE}')
            time.sleep(0.05)
        if s:
            self._send_input(f'textIM:{s}')
            time.sleep(0.05)
        self._send_input(f'keyDown:{HAIMA_KEY_ENTER}')
        self._send_input(f'keyUp:{HAIMA_KEY_ENTER}')
        time.sleep(0.06)
        self._ime_open = False

    def key_back(self, name='KEY_BACK') -> None:
        self.handle_control_check(name)
        logger.info('Key BACK (BilibiliCloud)')
        self._send_input(f'keyDown:{HAIMA_KEY_BACK}')
        time.sleep(0.04)
        self._send_input(f'keyUp:{HAIMA_KEY_BACK}')
        self._ime_open = False
