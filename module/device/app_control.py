import re

from alasio.ext.cache import cached_property
from alasio.logger import logger

from module.base.lang import set_game_lang
from module.config.server import (
    BILIBILI_CLOUD_HOST_PACKAGES,
    CN_CUSTOM_SERVER,
    BILIBILI_GAME_CENTER_DETAIL_URI,
    all_valid_packages,
    detect_server_from_package,
    is_bilibili_cloud_host_package,
    is_channel_sdk_package,
    is_promilia_package,
)
from module.device.connection import Connection
from module.exception import NeedPlayerError

# package: server_id across Official, Bilibili (B服), and all registered Android channels
VALID_PACKAGE = all_valid_packages()


class AppControl(Connection):
    _is_bilibili_cloud = False
    _server = None

    @property
    def is_bilibili_cloud(self) -> bool:
        """Whether this Android device runs Azur Promilia inside Bilibili Cloud Game (`云试玩`)."""
        _ = self.package
        return bool(self._is_bilibili_cloud)

    def _resolve_bilibili_cloud_host(self, installed: set[str] | None = None) -> str:
        if installed is None:
            output = self.adb_shell('pm list packages')
            installed = set(re.findall(r'package:(\S+)', output))
        fg = self.app_current()
        if fg in BILIBILI_CLOUD_HOST_PACKAGES and (not installed or fg in installed):
            return fg
        for pkg in BILIBILI_CLOUD_HOST_PACKAGES:
            if pkg in installed:
                return pkg
        raise NeedPlayerError('no_bilibili', 'Bilibili App (tv.danmaku.bili) is not installed on this device')

    @cached_property
    def package(self):
        """
        Package name of the game, resolved once, and the server it belongs to.

        Resolving the package decides the server, and the server decides which language's
        templates the Buttons load, so the game's own words are only ever matched in the
        language the game is actually showing.

        Returns:
            str:
        """
        package = self._detect_package()
        spec = detect_server_from_package('cn_bilibili_cloud' if self._is_bilibili_cloud else package)
        self._server = spec if spec is not None else CN_CUSTOM_SERVER
        set_game_lang(self._server.asset_lang)
        return package

    @property
    def server(self):
        """
        The server of the connected game, resolving the package if it is not resolved yet.

        Returns:
            ServerSpec:
        """
        _ = self.package
        return self._server

    @property
    def shop_ready(self):
        """
        Whether the shop tasks may run: the shop of a server whose payment words are not known buys with real money.

        Returns:
            bool:
        """
        return self.server.shop_ready

    def _detect_package(self):
        """
        Package name of the game, from Game.PackageName / Game.CustomPackage or auto-detected on the device.

        Returns:
            str:
        """
        self._is_bilibili_cloud = False
        package = str(getattr(self.config, 'Game_PackageName', 'auto') or 'auto').strip()
        custom = str(getattr(self.config, 'Game_CustomPackage', '') or '').strip()
        if package == 'custom':
            if custom:
                self._is_bilibili_cloud = is_bilibili_cloud_host_package(custom)
                spec = detect_server_from_package(custom)
                logger.attr('ChannelServer', spec.name if spec else f'自定义渠道 ({custom})')
                return custom
            raise NeedPlayerError(
                'no_custom_package', 'Game.PackageName is set to custom, but Game.CustomPackage is empty')
        if package == 'cn_bilibili_cloud' or is_bilibili_cloud_host_package(package):
            self._is_bilibili_cloud = True
            host_pkg = (
                self._resolve_bilibili_cloud_host()
                if package == 'cn_bilibili_cloud'
                else package
            )
            spec = detect_server_from_package('cn_bilibili_cloud')
            if spec is not None:
                logger.attr('ChannelServer', f'{spec.name} [{host_pkg}]')
            return host_pkg
        if package and package != 'auto':
            spec = detect_server_from_package(package)
            if spec is not None:
                logger.attr('ChannelServer', spec.name)
            return package

        output = self.adb_shell('pm list packages')
        installed = set(re.findall(r'package:(\S+)', output))
        found = [p for p in VALID_PACKAGE if p in installed]
        extra = sorted(p for p in installed if p not in VALID_PACKAGE and is_promilia_package(p))
        found.extend(extra)
        logger.attr('InstalledGame', found)
        if len(found) == 1:
            self._is_bilibili_cloud = is_bilibili_cloud_host_package(found[0])
            spec = detect_server_from_package(found[0])
            if spec is not None:
                logger.attr('ChannelServer', spec.name)
            return found[0]
        if len(found) > 1:
            fg = self.app_current()
            if fg in found:
                self._is_bilibili_cloud = is_bilibili_cloud_host_package(fg)
                spec = detect_server_from_package(fg)
                logger.info(f'Multiple game packages installed {found}; locking onto foreground package {fg}')
                if spec is not None:
                    logger.attr('ChannelServer', spec.name)
                return fg
            raise NeedPlayerError(
                'several_clients',
                f'Multiple game packages found: {found}, please select your channel in Game.PackageName')
        # Fallback: when no native 30GB game client is installed, check if Bilibili App is installed for B站云试玩!
        bili_hosts = [p for p in BILIBILI_CLOUD_HOST_PACKAGES if p in installed]
        if bili_hosts:
            self._is_bilibili_cloud = True
            fg = self.app_current()
            chosen = fg if fg in bili_hosts else bili_hosts[0]
            spec = detect_server_from_package('cn_bilibili_cloud')
            logger.info(f'No native game APK installed; auto-selecting Bilibili Cloud Game host {chosen}')
            if spec is not None:
                logger.attr('ChannelServer', f'{spec.name} [{chosen}]')
            return chosen
        raise NeedPlayerError('no_client', 'Azur Promilia is not installed on this device')

    def app_current(self):
        """
        Returns:
            str: Package name of the focused app, or '' if unknown
        """
        output = self.adb_shell('dumpsys window | grep -E "mCurrentFocus|mFocusedApp"')
        res = re.search(r'mCurrentFocus=Window\{\S+ \S+ ([\w.]+)/', output)
        if res:
            return res.group(1)
        res = re.search(r'mFocusedApp=.*? ([\w.]+)/', output)
        if res:
            return res.group(1)
        return ''

    def app_is_running(self):
        """
        Returns:
            bool: If the game (or active Bilibili Cloud Game host) is the focused app
        """
        package = self.app_current()
        logger.attr('Package_name', package)
        if package == self.package:
            return True
        if self.is_bilibili_cloud and package in BILIBILI_CLOUD_HOST_PACKAGES:
            return True
        return False

    def is_channel_sdk_focused(self) -> bool:
        """
        Returns:
            bool: True if a Bilibili account/SSO SDK window currently holds foreground focus
                while logging into the B服 game client.
        """
        if self.is_bilibili_cloud:
            return False
        return is_channel_sdk_package(self.app_current())

    def app_process_alive(self):
        if bool(self.adb_shell(f'pidof {self.package}').strip()):
            return True
        if self.is_bilibili_cloud:
            return any(bool(self.adb_shell(f'pidof {p}').strip()) for p in BILIBILI_CLOUD_HOST_PACKAGES)
        return False

    def app_start(self):
        pkg = self.package
        logger.info(f'App start: {pkg} (bilibili_cloud={self.is_bilibili_cloud})')
        if self.is_bilibili_cloud and pkg != 'com.bilibili.cloudgame':
            # Deep-link straight into Azur Promilia (id=111392) in Bilibili Game Center so Login can tap `云试玩`
            dl_out = self.adb_shell(
                f'am start -a android.intent.action.VIEW -d "{BILIBILI_GAME_CENTER_DETAIL_URI}" {pkg}'
            )
            if 'Error:' not in dl_out and 'unable to resolve' not in dl_out.lower():
                return
            logger.warning(f'Bilibili Game Center deep-link fallback to launcher: {dl_out.strip()[-200:]}')

        # monkey starts the launcher activity whatever its name is.
        # --pct-syskeys 0: on a device without physical keys monkey refuses to run otherwise
        # (** SYS_KEYS has no physical keys but with factor 2.0%.)
        output = self.adb_shell(
            f'monkey -p {pkg} -c android.intent.category.LAUNCHER --pct-syskeys 0 1')
        if 'Events injected: 1' in output:
            return
        logger.warning(f'monkey did not start the game: {output.strip()[-200:]}')
        # Start the launcher activity by its name
        output = self.adb_shell(
            f'cmd package resolve-activity --brief -c android.intent.category.LAUNCHER {pkg}')
        res = re.search(r'^([\w.]+/[\w.$]+)\s*$', output, re.MULTILINE)
        if not res:
            raise NeedPlayerError('no_client', f'Cannot find the launcher activity of {pkg}')
        self.adb_shell(f'am start -a android.intent.action.MAIN -c android.intent.category.LAUNCHER -n {res.group(1)}')

    def app_stop(self):
        pkg = self.package
        logger.info(f'App stop: {pkg}')
        self.adb_shell(f'am force-stop {pkg}')
