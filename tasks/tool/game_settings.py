from __future__ import annotations

import time
from typing import Iterable

from alasio.base.scheduler.task_entry import alasio_task
from alasio.base.timer import Timer
from alasio.logger import logger

from assets.base.popup.asset import POPUP_CONFIRM
from assets.redeem.asset import MENU_GOTO_SETTINGS, SETTINGS_CHECK
from assets.settings.asset import (
    SETTINGS_ADAPTIVE_OFF,
    SETTINGS_BOSS_INTRO_LABEL,
    SETTINGS_BOSS_INTRO_OFF,
    SETTINGS_DAMAGE_NUM_OFF,
    SETTINGS_GOTO_GRAPHICS,
    SETTINGS_GOTO_OTHER,
    SETTINGS_GRAPHICS_ON,
    SETTINGS_MINIMAP_LOCK_DIR,
    SETTINGS_MINIMAP_LOCK_LABEL,
    SETTINGS_OTHER_ON,
    SETTINGS_QUALITY_PERF,
)
from module.base.button import ClickButton, get_button
from module.base.lang import game_lang
from module.config.config_file import ConfigFile
from module.exception import GameNotRunningError, RequestHumanTakeover, TaskStop
from module.ocr.ocr import Ocr
from module.ui.draggable_list import DragList
from tasks.base.page import page_menu, page_settings
from tasks.base.ui import UI

# Right-column dropdown popup list inside page_settings (area = 420 * 470 = 197,400 px <= 420,000 px)
OCR_SETTINGS_DROPDOWN = Ocr((790, 140, 1210, 610), name='OCR_SETTINGS_DROPDOWN')
# Compact confirm dialog body check when switching graphics presets prompts a confirmation
OCR_SETTINGS_CONFIRM = Ocr((320, 230, 960, 480), name='OCR_SETTINGS_CONFIRM')

SETTINGS_QUALITY_DROPDOWN = ClickButton((860, 218, 1160, 252), name='SETTINGS_QUALITY_DROPDOWN')
SETTINGS_ADAPTIVE_DROPDOWN = ClickButton((860, 341, 1160, 374), name='SETTINGS_ADAPTIVE_DROPDOWN')
SETTINGS_DAMAGE_DROPDOWN = ClickButton((860, 403, 1160, 434), name='SETTINGS_DAMAGE_DROPDOWN')
SETTINGS_MINIMAP_DROPDOWN = ClickButton((860, 476, 1160, 512), name='SETTINGS_MINIMAP_DROPDOWN')
OTHER_SETTINGS_LIST = DragList(
    'OTHER_SETTINGS_LIST',
    area=(80, 145, 340, 535),
    drag_vector=(0.45, 0.58),
    drag_area=(240, 195, 520, 490),
)

FORBIDDEN_SETTINGS_WORDS = (
    '秘虹晶', '购买', '支付', '充值', '注销', '退出登录', '切换账号', '恢复默认', '删除', '放生',
    # JP: 購入 / 支払い / チャージ / ログアウト / アカウント削除 / 初期設定に戻す / 逃がす
    '購入', '支払', 'チャージ', 'ログアウト', '削除', '初期設定', '逃が',
)


def option_words(cn: str, jp: str) -> tuple[str, ...]:
    """The words of a dropdown option as the connected game shows them."""
    return (jp,) if game_lang() == 'jp' else (cn,)


# The automatic run after login tries a device this many times, then leaves it to the manual tool.
AUTO_CALIBRATE_MAX_ATTEMPTS = 2


def settings_state_file(config_name: str, folder: str | None = None) -> ConfigFile:
    return ConfigFile(config_name, 'game_settings', folder=folder)


def device_settings_fingerprint(config, device) -> str:
    platform = 'cloud_web' if getattr(device, 'is_cloud_web', False) else 'android'
    serial = (
        getattr(device, 'provider', 'official')
        if platform == 'cloud_web'
        else str(getattr(device, 'serial', '') or getattr(getattr(config, 'Emulator', None), 'Serial', '') or 'adb')
    )
    pkg = str(getattr(device, 'package', '') or 'auto')
    return f'{platform}:{serial}:{pkg}'


class GameSettings(UI):
    """
    In-game settings calibrator (`实用工具 -> 游戏设置一键校准` + one-time first-login auto-check):
    - `图像` tab (skipped cleanly on CloudWeb where the tab does not exist):
      - `画质` -> `性能` (`SETTINGS_QUALITY_PERF`)
      - `自适应画质` -> `关闭` (`SETTINGS_ADAPTIVE_OFF`)
      - `伤害跳字` -> `不显示` (`SETTINGS_DAMAGE_NUM_OFF`, optional when `HideDamageNumbers` is enabled)
    - `其他` tab:
      - `野外BOSS登场演出` -> `关闭` (`SETTINGS_BOSS_INTRO_OFF`)
      - `小地图锁定模式` -> `锁定方向` (`SETTINGS_MINIMAP_LOCK_DIR`)
    """

    @property
    def _is_cloud_web(self) -> bool:
        return bool(getattr(self.device, 'is_cloud_web', False))

    def _safe_confirm_settings_dialog(self) -> bool:
        if not self.appear(POPUP_CONFIRM):
            return False
        body = ' '.join(r.ocr_text for r in OCR_SETTINGS_CONFIRM.detect_and_ocr(self.device.image))
        if any(bad in body for bad in FORBIDDEN_SETTINGS_WORDS):
            logger.warning(f'GameSettings: refusing confirm dialog with protected text {body[:60]!r}')
            self.handle_popup_cancel(interval=1.5)
            return False
        if self.appear_then_click(POPUP_CONFIRM, interval=1.5):
            logger.info('GameSettings: confirmed graphics/settings apply prompt')
            return True
        return False

    def _select_tab(self, tab_on_asset, tab_goto_asset, label: str, timeout: float = 8.0) -> bool:
        deadline = Timer(timeout, count=10).start()
        for _ in self.loop(timeout=timeout + 2.0):
            if self._safe_confirm_settings_dialog():
                continue
            if self.appear(tab_on_asset):
                return True
            if self.appear_then_click(tab_goto_asset, interval=1.4):
                continue
            if deadline.reached():
                break
        logger.info(f'GameSettings: tab {label!r} is not available on this client')
        return False

    def _appear_on_row(self, asset, y1: int, y2: int, x1: int = 915, x2: int = 1090) -> bool:
        if 'appear' in self.__dict__:
            return bool(self.appear(asset))
        btn = get_button(asset)
        self.device.stuck_record_add(btn)
        return bool(btn.match(self.device.image, search=(x1, max(130, y1 - 12), x2, min(575, y2 + 12))))

    def _ensure_dropdown_option(
        self,
        check_asset,
        open_btn: ClickButton,
        option_tokens: Iterable[str],
        label: str,
        row_bounds: tuple[int, int] | None = None,
    ) -> bool:
        """Verify `check_asset` is active; otherwise open `open_btn` and select `option_tokens`."""
        def _is_checked() -> bool:
            if row_bounds is not None:
                return self._appear_on_row(check_asset, row_bounds[0], row_bounds[1], x1=915, x2=1085)
            return bool(self.appear(check_asset))

        if _is_checked():
            logger.attr(label, 'already calibrated')
            return True

        tokens = tuple(option_tokens)
        opened = False
        clicked_opt = False
        open_frames = 0
        step_timer = Timer(10.0, count=16).start()
        for _ in self.loop(timeout=12.0):
            if self._safe_confirm_settings_dialog():
                continue
            if _is_checked():
                logger.attr(label, f'set to {tokens[0]}')
                return True
            if step_timer.reached():
                break
            if not opened:
                if self.click_interval(open_btn, interval=1.6):
                    opened = True
                    open_frames = 0
                continue
            open_frames += 1
            if not clicked_opt and open_frames >= 2:
                rows = OCR_SETTINGS_DROPDOWN.detect_and_ocr(self.device.image)
                target_btn = None
                btn_area = getattr(open_btn, 'area', None)
                for row in rows:
                    txt = str(row.ocr_text or '').replace(' ', '').strip()
                    if not txt or any(bad in txt for bad in FORBIDDEN_SETTINGS_WORDS):
                        continue
                    row_area = getattr(row.button, 'area', None)
                    if (
                        btn_area is not None
                        and row_area is not None
                        and (btn_area[1] - 4) <= ((row_area[1] + row_area[3]) / 2.0) <= (btn_area[3] + 4)
                    ):
                        # Ignore the closed dropdown header box itself; only click expanded menu items
                        continue
                    if any(txt == tok or (tok in txt and len(txt) <= len(tok) + 2) for tok in tokens):
                        target_btn = row.button
                        break
                if target_btn is not None:
                    logger.info(f'GameSettings: selecting {label} -> {tokens[0]}')
                    self.device.click(target_btn)
                    clicked_opt = True
                elif open_frames >= 4:
                    # Re-open dropdown once if the list had not expanded after 4 frames
                    opened = False
        # Close any still-expanded dropdown list by tapping neutral left margin inside settings card
        if opened and not _is_checked():
            self.device.click(ClickButton((320, 160, 420, 190), name='SETTINGS_DROPDOWN_BLUR'))
        ok = _is_checked()
        if not ok:
            logger.warning(f'GameSettings: could not verify {label} -> {tokens[0]}')
        return ok

    def _calibrate_graphics_tab(self, hide_damage: bool = False) -> dict[str, bool]:
        results: dict[str, bool] = {}
        if not (self.appear(SETTINGS_GRAPHICS_ON) or self.appear(SETTINGS_GOTO_GRAPHICS)):
            logger.info('GameSettings: 图像 tab absent (CloudWeb stream), skipping graphics preset')
            return results
        if not self._select_tab(SETTINGS_GRAPHICS_ON, SETTINGS_GOTO_GRAPHICS, '图像'):
            return results
        results['graphics_performance'] = self._ensure_dropdown_option(
            SETTINGS_QUALITY_PERF,
            SETTINGS_QUALITY_DROPDOWN,
            option_words('性能', 'パフォーマンス'),
            'GraphicsQuality',
        )
        results['adaptive_graphics_off'] = self._ensure_dropdown_option(
            SETTINGS_ADAPTIVE_OFF,
            SETTINGS_ADAPTIVE_DROPDOWN,
            option_words('关闭', 'OFF'),
            'AdaptiveGraphics',
        )
        if hide_damage:
            results['damage_numbers_off'] = self._ensure_dropdown_option(
                SETTINGS_DAMAGE_NUM_OFF,
                SETTINGS_DAMAGE_DROPDOWN,
                option_words('不显示', '非表示'),
                'DamageNumbers',
            )
        return results

    def _ensure_boss_intro_off(self) -> bool:
        fade_wait = Timer(2.2, count=5).start()
        for _ in self.loop(timeout=3.2):
            if self.appear(SETTINGS_BOSS_INTRO_LABEL):
                break
            if fade_wait.reached():
                return False
        if not self.appear(SETTINGS_BOSS_INTRO_LABEL):
            return False
        lbl_area = get_button(SETTINGS_BOSS_INTRO_LABEL).area
        ly1, ly2 = int(lbl_area[1]), int(lbl_area[3])
        if self._appear_on_row(SETTINGS_BOSS_INTRO_OFF, ly1, ly2, x1=970, x2=1090):
            logger.attr('BossIntroCutscene', 'already 关闭')
            return True
        off_btn = ClickButton((995, max(140, ly1 - 4), 1072, min(575, ly2 + 4)), name='SETTINGS_BOSS_INTRO_OFF_CLICK')
        wait = Timer(5.0, count=6).start()
        for _ in self.loop(timeout=6.5):
            if self._appear_on_row(SETTINGS_BOSS_INTRO_OFF, ly1, ly2, x1=970, x2=1090):
                logger.attr('BossIntroCutscene', 'set to 关闭')
                return True
            if wait.reached():
                break
            self.click_interval(off_btn, interval=1.3)
        return self._appear_on_row(SETTINGS_BOSS_INTRO_OFF, ly1, ly2, x1=970, x2=1090)

    def _calibrate_other_tab(self, disable_boss_intro: bool = True, lock_minimap: bool = True) -> dict[str, bool]:
        results: dict[str, bool] = {}
        if not self._select_tab(SETTINGS_OTHER_ON, SETTINGS_GOTO_OTHER, '其他'):
            return results
        if disable_boss_intro:
            results['boss_intro_off'] = self._ensure_boss_intro_off()
        if lock_minimap:
            found = OTHER_SETTINGS_LIST.insight(
                self,
                find=lambda: True if self.appear(SETTINGS_MINIMAP_LOCK_LABEL, similarity=0.76) else None,
            )
            if found and self.appear(SETTINGS_MINIMAP_LOCK_LABEL, similarity=0.76):
                m_area = get_button(SETTINGS_MINIMAP_LOCK_LABEL).area
                my1, my2 = int(m_area[1]), int(m_area[3])
                dd_btn = ClickButton(
                    (860, max(140, my1 - 6), 1160, min(575, my2 + 6)),
                    name='SETTINGS_MINIMAP_DROPDOWN_DYN',
                )
                results['minimap_lock_dir'] = self._ensure_dropdown_option(
                    SETTINGS_MINIMAP_LOCK_DIR,
                    dd_btn,
                    option_words('锁定方向', '方向固定'),
                    'MinimapLockMode',
                    row_bounds=(my1, my2),
                )
            else:
                logger.warning('GameSettings: 小地图锁定模式 row not found on 其他 tab')
                results['minimap_lock_dir'] = False
        return results

    def calibrate_in_game_settings(
        self,
        hide_damage: bool = False,
        disable_boss_intro: bool = True,
        lock_minimap: bool = True,
        return_to_main: bool = True,
    ) -> dict[str, bool]:
        """Open `page_settings`, calibrate graphics & gameplay options, and return to `page_main`."""
        logger.hr('Calibrate game settings', level=2)
        if not self.appear(SETTINGS_CHECK):
            # Verify settings gear is unlocked (early tutorial accounts before unlocking main menu gear skip cleanly)
            self.ui_ensure(page_menu)
            if not self.appear(MENU_GOTO_SETTINGS):
                logger.info('GameSettings: settings gear not unlocked yet on main menu, skipping')
                if return_to_main:
                    self.ui_goto_main()
                return {}
            self.ui_ensure(page_settings)

        results: dict[str, bool] = {}
        results.update(self._calibrate_graphics_tab(hide_damage=hide_damage))
        results.update(self._calibrate_other_tab(disable_boss_intro=disable_boss_intro, lock_minimap=lock_minimap))

        if return_to_main:
            self.ui_goto_main()

        if results:
            fp = device_settings_fingerprint(self.config, self.device)
            st_file = settings_state_file(self.config.config_name)
            data = st_file.load()
            if all(results.values()):
                calibrated = dict(data.get('calibrated', {}))
                calibrated[fp] = {
                    'time': int(time.time()), 'results': results,
                    'options': calibration_options(hide_damage, disable_boss_intro, lock_minimap),
                }
                data['calibrated'] = calibrated
            else:
                # A row that cannot be found (e.g. a stream without that option) must not cost a full
                # settings walk at every login: count the attempt, the automatic run gives up after a few.
                attempts = dict(data.get('attempts', {}))
                attempts[fp] = int(attempts.get(fp, 0)) + 1
                data['attempts'] = attempts
            st_file.save(data)
        return results

    @alasio_task('GameSettings')
    def run(self):
        logger.hr('Game settings calibration', level=1)
        cfg_grp = getattr(self.config, 'GameSettings', None)
        hide_dmg = bool(getattr(cfg_grp, 'HideDamageNumbers', False))
        boss_off = bool(getattr(cfg_grp, 'DisableBossIntro', True))
        lock_mm = bool(getattr(cfg_grp, 'LockMinimapDirection', True))

        started_cloud = False
        try:
            if not self.device.app_is_running():
                from tasks.login.login import Login

                logger.info('GameSettings: starting game to calibrate in-game settings...')
                Login(config=self.config, device=self.device).app_start()
                started_cloud = self._is_cloud_web
            else:
                self.device.screenshot()
                if not self.appear(SETTINGS_CHECK):
                    self.ui_goto_main()
            res = self.calibrate_in_game_settings(
                hide_damage=hide_dmg,
                disable_boss_intro=boss_off,
                lock_minimap=lock_mm,
                return_to_main=True,
            )
            logger.attr('SettingsCalibrated', res)
        finally:
            if started_cloud and getattr(self.config.CloudGame, 'IdleExit', True):
                self.device.app_stop()


def calibration_options(hide_damage: bool, disable_boss_intro: bool, lock_minimap: bool) -> dict[str, bool]:
    """The choices of the card a calibration was done with: another choice needs another one"""
    return {
        'HideDamageNumbers': bool(hide_damage), 'DisableBossIntro': bool(disable_boss_intro),
        'LockMinimapDirection': bool(lock_minimap),
    }


def ensure_game_settings_calibrated_once(ui_task: UI) -> bool:
    """
    Lightweight one-time per-device settings check invoked right after `Login` enters `page_main`.
    Takes ~0.05ms once `(platform, serial, package)` has been calibrated on this config.
    """
    cfg = getattr(ui_task, 'config', None)
    dev = getattr(ui_task, 'device', None)
    if cfg is None or dev is None or not hasattr(cfg, 'config_name'):
        return False
    # Never run during offline unit-test mocks
    if not hasattr(dev, 'stuck_record_add') or not hasattr(dev, 'swipe'):
        return False
    # The login runs in other tasks, config.GameSettings has the defaults there
    if not cfg.cross_get('GameSettings', 'GameSettings', 'AutoCalibrate', default=True):
        return False

    try:
        fp = device_settings_fingerprint(cfg, dev)
        data = settings_state_file(cfg.config_name).load()
        hide_damage, disable_boss_intro, lock_minimap = (
            bool(cfg.cross_get('GameSettings', 'GameSettings', arg, default=default)) for arg, default in (
                ('HideDamageNumbers', False), ('DisableBossIntro', True), ('LockMinimapDirection', True)))
        options = calibration_options(hide_damage, disable_boss_intro, lock_minimap)
        done = (data.get('calibrated') or {}).get(fp)
        # Done before the options were written down: taken as done with the present ones
        if done is not None and 'options' not in done:
            data['calibrated'][fp] = {**done, 'options': options}
            settings_state_file(cfg.config_name).save(data)
            return False
        if done is not None and done['options'] == options:
            return False
        if int((data.get('attempts') or {}).get(fp, 0)) >= AUTO_CALIBRATE_MAX_ATTEMPTS:
            return False

        gs = GameSettings(config=cfg, device=dev)
        res = gs.calibrate_in_game_settings(
            hide_damage=hide_damage,
            disable_boss_intro=disable_boss_intro,
            lock_minimap=lock_minimap,
            return_to_main=True,
        )
        return bool(res)
    except (GameNotRunningError, RequestHumanTakeover, TaskStop):
        # The game is gone, or the player is asked for: that is no matter of the settings
        raise
    except Exception as e:
        logger.warning(f'Auto game settings calibration skipped: {e}')
        try:
            ui_task.ui_goto_main()
        except (GameNotRunningError, RequestHumanTakeover, TaskStop):
            raise
        except Exception:
            pass
        return False
