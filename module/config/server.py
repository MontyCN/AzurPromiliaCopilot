"""
Server registry for Azur Promilia (国服官服 / B服 / B服云游戏 / 日服).

Centralizes real Android package names, server display names, Bilibili SDK overlay package prefixes,
OCR/asset language metadata, and daily 04:00 server reset metadata.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Dict, Optional, Tuple

from alasio.base.servertime import ServerTime

DEFAULT_SERVER = 'cn_official'

# Bilibili Android clients capable of hosting B服 Cloud Game (`游戏中心 -> 云试玩 / 秒玩`)
BILIBILI_CLOUD_HOST_PACKAGES: Tuple[str, ...] = (
    'com.bilibili.cloudgame',
    'tv.danmaku.bili',
    'tv.danmaku.bilibilihd',
    'com.bilibili.app.in',
)
BILIBILI_GAME_CENTER_DETAIL_URI = 'bilibili://game_center/detail?id=111392'


@dataclass(frozen=True)
class ServerSpec:
    """Metadata for an Azur Promilia server."""
    id: str
    name: str
    name_en: str
    packages: Tuple[str, ...]
    ocr_lang: str = 'zh-CN'
    asset_lang: str = 'cn'
    utc_offset: int = 8
    reset_hour: int = 4
    reset_minute: int = 0
    timezone_name: str = 'UTC+8'
    is_cloud_host: bool = False
    # Shop prices of the server are real money until the words that guard a payment exist in its language
    shop_ready: bool = True

    @property
    def primary_package(self) -> str:
        return self.packages[0]

    @property
    def reset_time_str(self) -> str:
        return f'{self.reset_hour:02d}:{self.reset_minute:02d}'

    def servertime(self) -> ServerTime:
        return ServerTime(self.utc_offset)


SERVERS: Dict[str, ServerSpec] = {
    'cn_official': ServerSpec(
        id='cn_official',
        name='国服官服',
        name_en='CN Official',
        packages=('com.manjuu.promilia',),
    ),
    'cn_bilibili': ServerSpec(
        id='cn_bilibili',
        name='B服（哔哩哔哩）',
        name_en='CN Bilibili',
        packages=('com.manjuu.promilia.bilibili', 'com.bilibili.promilia'),
    ),
    'cn_bilibili_cloud': ServerSpec(
        id='cn_bilibili_cloud',
        name='B服云游戏（哔哩哔哩云试玩）',
        name_en='CN Bilibili Cloud',
        packages=BILIBILI_CLOUD_HOST_PACKAGES,
        is_cloud_host=True,
    ),
    'jp_official': ServerSpec(
        id='jp_official',
        name='日服（Yostar）',
        name_en='JP Official (Yostar)',
        packages=('com.Yostar.AzurpromiliaJP',),
        ocr_lang='ja-JP',
        asset_lang='jp',
        # The game runs on one server clock for every server, UTC+8: the tables say 04:00 and the JP texts say the
        # login bonus comes at 05:00 (JST), the abyss countdown of the JP client agrees with 04:00 UTC+8
        utc_offset=8,
        timezone_name='UTC+8 (05:00 JST)',
    ),
}

CN_CUSTOM_SERVER = ServerSpec(
    id='cn_custom',
    name='国服自定义包',
    name_en='CN Custom Package',
    packages=(),
)

PACKAGE_TO_SERVER: Dict[str, ServerSpec] = {
    pkg.lower(): spec
    for spec in SERVERS.values()
    if not spec.is_cloud_host
    for pkg in spec.packages
}
PACKAGE_TO_SERVER['com.bilibili.cloudgame'] = SERVERS['cn_bilibili_cloud']
PACKAGE_TO_SERVER['cn_bilibili_cloud'] = SERVERS['cn_bilibili_cloud']

# Pattern matching official / Bilibili / custom Azur Promilia Android package names
_PROMILIA_PKG_RE = re.compile(
    r'^com\.(?:[\w.]+\.)?(?:manjuu\.promilia|bilibili\.promilia|jimi\.azurpromilia|yostar\.azurpromiliajp)'
    r'(?:\.[\w.]+)?$',
    re.IGNORECASE,
)

# Transient foreground SDK packages that may briefly take window focus during Bilibili SSO login
CHANNEL_SDK_PACKAGE_PREFIXES: Tuple[str, ...] = (
    'tv.danmaku.bili',
    'com.bilibili.',
    'com.bsgamesdk.',
)


def is_promilia_package(pkg: Optional[str]) -> bool:
    """Return True if `pkg` is a known or custom Azur Promilia Android package."""
    if not pkg or not isinstance(pkg, str):
        return False
    norm = pkg.strip().lower()
    if not norm or norm in ('auto', 'custom'):
        return False
    return norm in PACKAGE_TO_SERVER or bool(_PROMILIA_PKG_RE.match(norm))


def is_channel_sdk_package(pkg: Optional[str]) -> bool:
    """Return True if `pkg` belongs to the Bilibili account/login SDK."""
    if not pkg or not isinstance(pkg, str):
        return False
    norm = pkg.strip().lower()
    if not norm or is_promilia_package(norm):
        return False
    return any(norm == pref.rstrip('.') or norm.startswith(pref) for pref in CHANNEL_SDK_PACKAGE_PREFIXES)


def is_system_question_package(pkg: Optional[str]) -> bool:
    """
    Return True if `pkg` is the part of Android that asks the player something over the game: a permission, or an
    installation (which asks for permissions as well up to Android 9). com.lbe.security.miui asks on MIUI.
    """
    if not pkg or not isinstance(pkg, str):
        return False
    norm = pkg.strip().lower()
    return norm.endswith(('.permissioncontroller', '.packageinstaller')) or norm == 'com.lbe.security.miui'


def is_bilibili_cloud_host_package(pkg: Optional[str]) -> bool:
    """Return True if `pkg` is a Bilibili Android client / container hosting Bilibili Cloud Game."""
    if not pkg or not isinstance(pkg, str):
        return False
    norm = pkg.strip().lower()
    return norm == 'cn_bilibili_cloud' or norm in BILIBILI_CLOUD_HOST_PACKAGES


def detect_server_from_package(pkg: Optional[str]) -> Optional[ServerSpec]:
    """Detect the `ServerSpec` for an Android package name."""
    if not pkg or not isinstance(pkg, str):
        return None
    norm = pkg.strip().lower()
    if not norm or norm in ('auto', 'custom'):
        return None
    if norm in BILIBILI_CLOUD_HOST_PACKAGES:
        return SERVERS['cn_bilibili_cloud']
    direct = PACKAGE_TO_SERVER.get(norm)
    if direct is not None:
        return direct
    if not _PROMILIA_PKG_RE.match(norm):
        return None
    if 'yostar' in norm or norm.endswith('jp'):
        return SERVERS['jp_official']
    if 'bilibili' in norm or norm.endswith('.bili') or 'bili' in norm.split('.'):
        return SERVERS['cn_bilibili']
    return CN_CUSTOM_SERVER


def all_valid_packages(include_cloud_hosts: bool = False) -> Dict[str, str]:
    """
    Return `{package_name: server_id}` in canonical priority order across registered servers.

    General-purpose video apps (`tv.danmaku.bili*`) are excluded when `include_cloud_hosts=False` so
    having the Bilibili video app installed alongside a native game APK never triggers a false
    multi-package conflict during `Game.PackageName == 'auto'` detection.
    """
    out: Dict[str, str] = {}
    for spec in SERVERS.values():
        if spec.is_cloud_host and not include_cloud_hosts:
            if 'com.bilibili.cloudgame' in spec.packages:
                out['com.bilibili.cloudgame'] = spec.id
            continue
        for pkg in spec.packages:
            out[pkg] = spec.id
    return out
