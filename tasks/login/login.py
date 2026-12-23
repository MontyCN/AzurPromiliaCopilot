import re
import time

import cv2
import numpy as np
from alasio.base.image.color import rgb2luma
from alasio.base.scheduler.task_entry import alasio_task
from alasio.base.timer import Timer
from alasio.logger import logger

from assets.login.asset import (
    LOGIN_AGE_RATING, LOGIN_DOWNLOAD_FAILED, LOGIN_DOWNLOAD_RETRY, LOGIN_START, LOGIN_UPDATE_CHECK,
    LOGIN_UPDATE_CONFIRM)
from assets.base.popup.asset import POPUP_CONFIRM
from module.base.button import ClickButton
from module.base.frames import save_frame
from module.config.server import is_system_question_package
from module.exception import (
    GameMaintenanceError, GameNotRunningError, GameUpdateError, NeedPlayerError, OtherDeviceError, TaskStop,
    server_notice)
from module.ocr.ocr import Ocr
from module.pause import PauseRecord
from tasks.base.rescue import find_client_check
from tasks.base.ui import UI

# Progress of a resource update at the bottom of the title artwork:
# "(91.66%)", "12.88M/s(412.12M/454.82M)", "更新中", then "资源合并中"
# Ends above the 「48ms UID:…」 line at y=690..720, the progress text is at y=660..682
OCR_UPDATE_PROGRESS = Ocr((0, 560, 1280, 688), name='OCR_UPDATE_PROGRESS')
UPDATE_SHARE = re.compile(r'[(（]\d{1,3}(?:\.\d+)?%[)）]')
# Centered modal region used by Bilibili Game SDK (B服) and CN channel SDK user-agreement / one-click login cards
OCR_CHANNEL_SDK = Ocr((180, 70, 1100, 660), name='OCR_CHANNEL_SDK')
# Seconds until a screen without anything to press is read again though it looks the same
SDK_SCREEN_SECONDS = 15
SDK_AGREEMENT_SCROLL_START = (640, 390)
SDK_AGREEMENT_SCROLL_END = (640, 220)

# A dialog about a new version of the app. How the client words it is not known (it is in none of its tables): confirmed
# once like any dialog here, when it comes back only the player can install the new version
NEW_VERSION_WORDS = ('新版本', '最新版本', '版本过低', '版本过旧', '应用商店', '最新バージョン', 'ストア')
NEW_VERSION_CLICKS = 3

# The start label of the title page, CN then JP
TITLE_START_WORDS = ('开始旅程', '旅を始める')
SDK_FORBIDDEN_WORDS = ('秘虹晶', '购买', '支付', '充值', '金额', '抽取', '放生', '解散', '注销')
SDK_REALNAME_WORDS = ('实名认证', '身份证号', '真实姓名')
# The 飞信订约 (monthly card) 附加服务 letter shown once to subscribers after login: no close text or button,
# a tap outside the letter closes it. Reported 12-21: the run read it every 3 s and tapped nothing.
SUBSCRIPTION_LETTER_WORDS = ('订约', '伝書契約')
SUBSCRIPTION_LETTER_CLOSE = ClickButton((1170, 640, 1250, 690), name='SUBSCRIPTION_LETTER_CLOSE')
SDK_MANUAL_INPUT_WORDS = ('请输入手机号', '请输入密码', '请输入账号', '获取验证码', '扫码登录')
SDK_SAVED_ACCOUNT_MARKERS = (
    '欢迎回来', '切换账号', '其他账号', '其他方式', '上次登录', '已登录', '授权登录', '一键登录', '快速游戏',
    '哔哩哔哩', 'bilibili',
)
SDK_LOGIN_BTN_TEXTS = ('登录', '进入游戏', '确认登录', '授权登录', '立即登录', '一键登录')
SDK_AGREE_BTN_TEXTS = ('同意', '同意并继续', '同意并进入')

# Bilibili App Cloud Game (`tv.danmaku.bili` 游戏中心「云试玩 / 秒玩」) lobby & queue keywords
BILI_CLOUD_LAUNCH_TEXTS = ('云试玩', '秒玩', '开始云游戏', '进入云游戏', '继续云游戏', '立即秒玩', '启动云游戏')
BILI_CLOUD_FORBIDDEN_WORDS = (
    '下载', '安装', '更新客户端', '预下载', '充值', '购买', '支付', '开通', '大会员', '续费', '礼包',
)
BILI_CLOUD_QUEUE_WORDS = ('排队中', '当前排队', '预计等待', '前方还有', '正在分配云端', '正在连接云端', '云游戏加载中')
BILI_CLOUD_OUT_OF_TIME_WORDS = ('时长不足', '免费时长已用完', '试玩时长已用完', '剩余0分钟', '时长已耗尽')
BILI_CLOUD_SAFE_DISMISS_TEXTS = ('知道了', '我知道了', '继续游戏', '进入游戏', '继续试玩', '确定')


def is_update_progress(text):
    """
    Both steps show their share in brackets whatever the language, 「(58.87%) 资源合并中」 has no speed; the words and
    the speed are for a frame where the share was not read.
    """
    return bool(UPDATE_SHARE.search(text)) or any(word in text for word in ('更新中', '资源合并', 'M/s'))  # cn-only: ok


class Login(UI):
    def app_stop(self):
        logger.hr('App stop')
        self.device.app_stop()

    def app_start(self):
        logger.hr('App start')
        self.device.app_start()
        self.app_login()

    def app_restart(self):
        logger.hr('App restart')
        self.device.app_stop()
        self.device.app_start()
        self.app_login()

    def app_login(self):
        """
        handle_app_login(). A system window nobody answers can be of another app, an installation it offers: the start
        of the game brings the game in front of it. So the game is started once more, only a question that is there
        again after that is one of the game and waits for the player.

        Raises:
            NeedPlayerError: If nobody answers the question after the second start either
        """
        try:
            self.handle_app_login()
        except NeedPlayerError as e:
            if e.key != 'system_question':
                raise
            logger.warning(f'{e}. Start the game once more, a window of another app is gone then')
            self.device.app_stop()
            self.device.app_start()
            self.handle_app_login()

    def update_progress(self):
        """
        Returns:
            str: Text of the resource update progress, '' if no update is going on
        """
        texts = [r.ocr_text for r in OCR_UPDATE_PROGRESS.detect_and_ocr(self.device.image)]
        text = ' '.join(texts)
        return text if is_update_progress(text) else ''

    def handle_channel_sdk_login(self, rows=None) -> bool:
        """
        Handle pre-title Bilibili Game SDK (B服) and CN channel SDK dialogs safely:
        1. Authorized game / channel SDK User Agreement & Privacy Policy (`用户协议` + `隐私政策` -> `同意`).
        2. Saved-account one-click SDK login confirm (`登录` / `进入游戏` / `授权登录`, never `切换账号`).
        3. Pre-login `适龄提示` / `健康游戏忠告` notice dismissal (`知道了` / `确定`).
        4. Clean `RequestHumanTakeover` when initial manual sign-in or real-name verification is required.
        """
        if rows is None:
            rows = OCR_CHANNEL_SDK.detect_and_ocr(self.device.image)
        if not rows:
            return False

        texts = [str(r.ocr_text or '').replace(' ', '').strip() for r in rows]
        joined = ' '.join(t for t in texts if t)
        if not joined:
            return False
        if any(bad in joined for bad in SDK_FORBIDDEN_WORDS):
            return False
        if any(rn in joined for rn in SDK_REALNAME_WORDS):
            raise NeedPlayerError('real_name', 'Channel SDK requested real-name verification')

        # 1. User Agreement & Privacy Policy modal (authorized by project rules)
        if ('协议' in joined and ('隐私' in joined or '重新阅读' in joined)) or '隐私政策' in joined:
            agree_candidates = []
            read_row = None
            for r, txt in zip(rows, texts):
                if txt in SDK_AGREE_BTN_TEXTS or (txt.startswith('同意') and '不同意' not in txt and len(txt) <= 6):
                    agree_candidates.append(r.button)
                if ('已阅读' in txt or '阅读并同意' in txt or '仔细阅读' in txt) and read_row is None:
                    read_row = (r.button, txt)
            agree_btn = None
            if len(agree_candidates) == 1:
                agree_btn = agree_candidates[0]
            elif len(agree_candidates) > 1:
                # Secondary confirmation dialog (e.g. `重新阅读` / `同意`) sits in front of a dimmed
                # background dialog that also has `同意`; pick the brightest (foreground) button.
                img = getattr(self.device, 'image', None)
                best_luma = -1.0
                for cand in agree_candidates:
                    luma = 0.0
                    if img is not None and getattr(img, 'ndim', 0) >= 2:
                        x1, y1, x2, y2 = cand.area
                        crop = img[max(0, y1):max(y1 + 1, y2), max(0, x1):max(x1 + 1, x2)]
                        if crop.size > 0:
                            luma = float(crop.mean())
                    if luma > best_luma:
                        best_luma = luma
                        agree_btn = cand
            if agree_btn is not None:
                is_secondary_confirm = '重新阅读' in joined
                attempts = getattr(self, '_sdk_agree_attempts', 0)
                if not is_secondary_confirm:
                    if read_row is not None and attempts <= 1:
                        btn, rtxt = read_row
                        x1, y1, _x2, y2 = btn.area
                        cy = (y1 + y2) // 2
                        # If OCR absorbed the circle/box glyph into the text bbox, tap its left edge;
                        # otherwise tap the checkbox icon immediately to the left of the text.
                        if rtxt and rtxt[0] in ('o', 'O', '0', '○', '◯', '口', '□', '●'):
                            cx = min(1270, x1 + 10)
                        else:
                            cx = max(185, x1 - 16)
                        self.device.click(ClickButton((cx - 8, cy - 8, cx + 8, cy + 8), name='SDK_AGREE_CHECKBOX'))
                    if attempts >= 1 and hasattr(self.device, 'swipe'):
                        self.device.swipe(SDK_AGREEMENT_SCROLL_START, SDK_AGREEMENT_SCROLL_END)
                    self._sdk_agree_attempts = attempts + 1
                logger.info('Accepting game / channel SDK User Agreement & Privacy Policy')
                self.device.click(agree_btn)
                return True

        # 2. Saved-account Bilibili (B服) & channel SDK login card
        joined_lower = joined.lower()
        needs_manual = any(w in joined for w in SDK_MANUAL_INPUT_WORDS)
        has_saved_context = any(m in joined or m in joined_lower for m in SDK_SAVED_ACCOUNT_MARKERS)

        login_btn = None
        for r, txt in zip(rows, texts):
            if any(skip in txt for skip in ('切换', '其他', '注册', '找回', '退出', '不同意', '拒绝')):
                continue
            if txt in SDK_LOGIN_BTN_TEXTS:
                login_btn = r.button
                break

        if needs_manual and not ('快速游戏' in joined or ('进入游戏' in joined and has_saved_context)):
            misses = getattr(self, '_sdk_unauth_frames', 0) + 1
            self._sdk_unauth_frames = misses
            if misses >= 4:
                raise NeedPlayerError('game_login', 'Channel SDK requires initial account sign-in')
            return False

        self._sdk_unauth_frames = 0
        if has_saved_context and login_btn is not None:
            logger.info('Confirming saved Bilibili / channel SDK account login')
            self.device.click(login_btn)
            return True

        # 3. Pre-login age-rating / health notice dialog (`适龄提示` / `健康游戏忠告`)
        if '适龄提示' in joined or '健康游戏忠告' in joined:
            for r, txt in zip(rows, texts):
                if txt in ('知道了', '确定', '确认'):
                    logger.info('Dismissing pre-login age/health notice')
                    self.device.click(r.button)
                    return True

        # 4. 飞信订约 附加服务 letter (monthly card bonus): tap the blank corner outside the letter
        if '附加服务' in joined or '付加サービス' in joined:
            if any(word in joined for word in SUBSCRIPTION_LETTER_WORDS):
                logger.info('Closing the 飞信订约 附加服务 letter')
                self.device.click(SUBSCRIPTION_LETTER_CLOSE)
                return True

        # 5. Title-screen `开始旅程` text fallback (when fade animation or CloudWeb stream compression
        # causes `LOGIN_START` template matching to miss on the first frame)
        for _r, txt in zip(rows, texts):
            if txt in TITLE_START_WORDS or (any(w in txt for w in TITLE_START_WORDS) and len(txt) <= 8):
                logger.info('Clicking title-screen 开始旅程 via OCR')
                self.device.click(LOGIN_START)
                self._login_start_clicked = True
                return True

        return False

    def _tap_dynamic_screen_button(self, button: ClickButton, is_portrait: bool = False) -> None:
        """
        Tap an OCR-detected button accurately even when Bilibili App's Game Center detail page is
        still in portrait (720x1280) before transitioning to the landscape (1280x720) cloud stream.
        """
        x1, y1, x2, y2 = button.area
        cx = int((x1 + x2) // 2)
        cy = int((y1 + y2) // 2)
        if is_portrait and hasattr(self.device, 'adb_shell'):
            logger.info(f'Tap portrait Bilibili Cloud UI ({cx}, {cy}) @ {button.name}')
            self.device.adb_shell(f'input tap {cx} {cy}')
            return
        self.device.click(button)

    def handle_bilibili_cloud_lobby(self) -> bool:
        """
        Screenshot-driven state machine for Bilibili Android Cloud Game (`tv.danmaku.bili` 游戏中心「云试玩」):
        1. Taps `云试玩` / `秒玩` / `开始云游戏` on the Biligame detail page
           (strictly avoiding `下载` / `安装` / `充值` / `大会员`).
        2. Keeps `stuck_record_clear()` alive while waiting in Bilibili Cloud queue (`排队中` / `预计等待`).
        3. Dismisses non-spending cloud trial duration / network / floating-ball tips (`知道了` / `继续游戏`).
        4. Raises clean `RequestHumanTakeover` if Bilibili App is signed out or free trial minutes are exhausted.
        """
        if not getattr(self.device, 'is_bilibili_cloud', False):
            return False
        img = getattr(self.device, 'image', None)
        if img is None or getattr(img, 'ndim', 0) < 2:
            return False
        h, w = img.shape[:2]
        if w < 320 or h < 320:
            return False
        is_portrait = h > w

        ocr_full = Ocr((0, 0, w, h), name='OCR_BILI_CLOUD_LOBBY')
        rows = ocr_full.detect_and_ocr(img)
        if not rows:
            return False

        texts = [str(r.ocr_text or '').replace(' ', '').strip() for r in rows]
        joined = ' '.join(t for t in texts if t)
        if not joined:
            return False

        # 1. Free cloud trial duration exhausted -> never purchase paid time or VIP!
        if any(w_out in joined for w_out in BILI_CLOUD_OUT_OF_TIME_WORDS):
            logger.critical('B站云游戏免费试玩时长已用完，APC 绝不自动充值或购买时长，已安全停止')
            raise NeedPlayerError('cloud_time', 'B站云游戏试玩时长已用完')

        # 2. Bilibili App not logged in on cloud trial gate
        if ('请先登录' in joined or '登录后即可' in joined or '登录哔哩哔哩' in joined) and not any(
            k in joined for k in (*TITLE_START_WORDS, '切换账号', '欢迎回来')
        ):
            logger.critical('哔哩哔哩客户端尚未登录账号，请先在哔哩哔哩 App 中完成登录后再启动')
            raise NeedPlayerError('bilibili_login', '请先在哔哩哔哩 App 中登录账号')

        # 3. Cloud queue / cloud VM allocation progress -> keep stuck detector alive
        if any(qw in joined for qw in BILI_CLOUD_QUEUE_WORDS):
            q_lines = [t for t in texts if any(k in t for k in ('排队', '等待', '分配', '连接', '加载', '人'))]
            logger.info(f'[BiliCloudQueue] {" | ".join(q_lines[:3]) or "排队连接中"}')
            self.device.stuck_record_clear()
            return True

        # 4. Game Center detail page / cloud lobby launch button (`云试玩` / `秒玩` / `开始云游戏`)
        for r, txt in zip(rows, texts):
            if any(bad in txt for bad in BILI_CLOUD_FORBIDDEN_WORDS):
                continue
            if txt in BILI_CLOUD_LAUNCH_TEXTS or any(
                lbl in txt and len(txt) <= len(lbl) + 4 for lbl in BILI_CLOUD_LAUNCH_TEXTS
            ):
                logger.info(f'Clicking Bilibili Cloud Game launch button: {txt}')
                self._tap_dynamic_screen_button(r.button, is_portrait=is_portrait)
                self.device.stuck_record_clear()
                return True

        # 5. Non-spending cloud trial / network / resolution / floating-ball notice modal
        has_payment_context = any(p in joined for p in ('充值', '购买', '支付', '开通大会员', '金额', '元/'))
        if not has_payment_context and any(
            ctx in joined for ctx in ('云试玩', '云游戏', '试玩时长', '本次可玩', '剩余时长', '网络波动', '悬浮球')
        ):
            for r, txt in zip(rows, texts):
                if txt in BILI_CLOUD_SAFE_DISMISS_TEXTS:
                    logger.info(f'Dismissing Bilibili Cloud notice: {txt}')
                    self._tap_dynamic_screen_button(r.button, is_portrait=is_portrait)
                    return True

        return False

    def check_login_notice(self, text):
        """
        Args:
            text (str): Read off a dialog, or off the middle of the screen

        Raises:
            GameMaintenanceError: The servers are down, a confirm only leads back to the title page
            GameUpdateError: The client has to be restarted or updated
            OtherDeviceError: The account is in use elsewhere, a confirm would log it out there
            NeedPlayerError: The game reports the client
        """
        error = server_notice(text)
        # A lost connection is retried by the confirm
        if isinstance(error, (GameMaintenanceError, GameUpdateError, OtherDeviceError, NeedPlayerError)):
            logger.warning(f'Login refused: {text}')
            if not isinstance(error, NeedPlayerError):
                # Those are kept by the scheduler, the text of a ban has the UID
                save_frame(self.device.image, 'login', 'refused', keep=30)
            raise error

    def handle_login_dialog(self):
        """
        A dialog before the world is about going on: retry the connection, take a notice

        Returns:
            bool: If confirmed

        Raises:
            GameMaintenanceError, GameUpdateError, OtherDeviceError, NeedPlayerError: See check_login_notice()
        """
        if not self.appear(POPUP_CONFIRM):
            self._new_version_left = True
            return False
        if not self.appear(POPUP_CONFIRM, interval=2):
            return False
        text = self.dialog_text()
        logger.attr('LoginDialog', text)
        self.check_login_notice(text)
        if any(word in text for word in NEW_VERSION_WORDS):
            # A click may not register, the dialog has to come back or stay
            if self._new_version_asked >= NEW_VERSION_CLICKS or self._new_version_asked and self._new_version_left:
                raise GameUpdateError(text)
            self._new_version_asked += 1
            self._new_version_left = False
        save_frame(self.device.image, 'login', 'dialog', keep=30)
        self.device.click(POPUP_CONFIRM)
        return True

    def handle_app_login(self):
        """
        From the launch of the game to the world HUD

        Pages:
            in: Any page after the game process started
            out: page_main

        Raises:
            GameNotRunningError: If the game died during login
            GameMaintenanceError: If the servers are down
            GameUpdateError: If the client has to be restarted or updated
            OtherDeviceError: If the account logs in on another device meanwhile
        """
        logger.hr('App login')
        app_timer = Timer(8).start()
        # How long a live process may stay out of the front before the game counts as lost
        behind = Timer(60)
        # How long a question of Android over the game waits for the player
        question = Timer(120)
        sdk_timer = Timer(2.5).start()
        self._sdk_agree_attempts = 0
        self._sdk_unauth_frames = 0
        self._sdk_screen, self._sdk_screen_time = None, 0.
        self._login_start_clicked = False
        self._new_version_asked = 0
        self._new_version_left = False
        middle_text = ''
        # The start label fades in and out on the title page, click the fixed
        # position when the title page itself has been there for a while
        title_timer = Timer(12, count=20)
        # The rewards of the day pop up a moment after the world HUD shows
        main_timer = Timer(3, count=6)
        # A big resource update takes longer than the stuck timer, its progress keeps the login alive
        update_timer = Timer(20).start()
        update_progress = ''
        self.device.stuck_record_clear()
        for _ in self.loop(skip_first=False):
            # Launching, downloading resources and entering the world can all be slow
            self.device.stuck_record_add('LOGIN_LOADING')

            # Portrait Bilibili App Game Center lobby (720x1280) before `云试玩` switches to 1280x720 landscape:
            # skip landscape-only fixed-coordinate template checks until the 1280x720 game stream is active.
            img_shape = getattr(self.device.image, 'shape', (720, 1280))
            if img_shape[0] > img_shape[1] and getattr(self.device, 'is_bilibili_cloud', False):
                if sdk_timer.reached():
                    sdk_timer.reset()
                    self.handle_bilibili_cloud_lobby()
                continue

            # End
            if self.is_in_main():
                # No update goes on in the world, its read cost 2-5 s of the confirm
                update_timer.reset()
                if not main_timer.started():
                    main_timer.start()
                if main_timer.reached():
                    logger.info('Login to main confirm')
                    break
            else:
                main_timer.clear()
            # the game resumes in a dorm (宿舍) left there: its HUD is no page_main
            if self.handle_dorm():
                main_timer.clear()
                continue

            # Watch if game alive (tolerating transient channel SSO SDK overlay windows on B服 / 渠道服)
            if question.started() or app_timer.reached():
                if self.device.app_is_running():
                    behind.clear()
                    question.clear()
                elif (
                    hasattr(self.device, 'is_channel_sdk_focused')
                    and self.device.is_channel_sdk_focused()
                    and hasattr(self.device, 'app_process_alive')
                    and self.device.app_process_alive()
                ):
                    # The player may need longer to log in than both timers have
                    behind.clear()
                    question.clear()
                    logger.info(f'Channel SDK overlay active ({self.device.app_current()}), waiting for SDK login')
                elif self.handle_system_question(question):
                    # Nothing is clicked while it is there
                    behind.clear()
                    continue
                elif (
                    hasattr(self.device, 'app_process_alive')
                    and self.device.app_process_alive()
                    and not behind.start().reached()
                ):
                    # A process that is there but not in front for a moment: the system is busy loading the world,
                    # the window query answers nothing (JP 12-11, load 14), the process list does not lie
                    question.clear()
                    logger.info('Game process alive, waiting for foreground window')
                else:
                    logger.error('Game died during launch')
                    if self._new_version_asked:
                        raise GameUpdateError('Game closed after its question about a new version')
                    raise GameNotRunningError('Game not running')
                app_timer.reset()

            # A resource update before login: 需要更新…的游戏资源 with 退出 / 确定. The download and the
            # merge of the resources follow on the title artwork, then the login goes on as usual
            if self.appear(LOGIN_UPDATE_CHECK) and self.appear_then_click(LOGIN_UPDATE_CONFIRM, interval=5):
                logger.info('Game resource update, download it')
                continue
            # A download of the update that failed (JP 12-18: 一部ファイルのダウンロードに失敗しました, 終了 / 再試行)
            if self.appear(LOGIN_DOWNLOAD_FAILED) and self.appear_then_click(LOGIN_DOWNLOAD_RETRY, interval=5):
                logger.warning('Resource download failed, retry')
                continue
            if update_timer.reached():
                update_timer.reset()
                progress = self.update_progress()
                if progress and progress != update_progress:
                    logger.info(f'Resource update: {progress}')
                    self.device.stuck_record_clear()
                update_progress = progress
                if not progress:
                    # A dialog with other buttons than the usual ones
                    # or an announcement that opens: read twice the same
                    text = self.dialog_text()
                    if text and text == middle_text:
                        self.check_login_notice(text)
                    middle_text = text

            # Title page. A question that came up since the last look must not take the tap
            if self.appear(LOGIN_START, interval=5):
                if self.handle_system_question(question):
                    continue
                self.device.click(LOGIN_START)
                self._login_start_clicked = True
                title_timer.clear()
                continue
            # B服 (Bilibili SDK / Bilibili Cloud) & pre-login User Agreement modal
            # (skip heavy full-screen OCR on dark splash/epilepsy frames and once 开始旅程 transitions to loading)
            on_title = self.appear(LOGIN_AGE_RATING)
            # Not on the world HUD: a read of the whole screen takes 3 s, and each of the frames that confirm the HUD
            # had one (12-23: 24 s instead of 3)
            if sdk_timer.reached() and not main_timer.started() and (
                not self._login_start_clicked or on_title or self._has_bright_sdk_modal()
            ):
                sdk_timer.reset()
                if self.handle_system_question(question):
                    continue
                if getattr(self.device, 'is_bilibili_cloud', False) and self.handle_bilibili_cloud_lobby():
                    title_timer.clear()
                    continue
                if self._should_run_channel_sdk_ocr(on_title) and self._sdk_screen_changed():
                    if self.handle_channel_sdk_login():
                        self._sdk_screen = None
                        title_timer.clear()
                        continue
            if on_title:
                if not title_timer.started():
                    title_timer.start()
                if title_timer.reached():
                    if self.handle_system_question(question):
                        continue
                    logger.info('Title page without start label, click start anyway')
                    self.device.click(LOGIN_START)
                    self._login_start_clicked = True
                    title_timer.reset()
                    continue
            else:
                title_timer.clear()

            # Popups after login: rewards of the day, sign-in
            if self.ui_additional():
                continue
            if self.handle_login_dialog():
                continue

        from tasks.tool.game_settings import ensure_game_settings_calibrated_once

        ensure_game_settings_calibrated_once(self)
        return True

    def handle_system_question(self, timer):
        """
        Android asks something in front of the running game, e.g. if it may send notifications. Once that was answered
        for good the window only flashes up at every start (JP 12-22: taken for a game that died). The answer is the
        choice of the player, APC does not give it.

        Args:
            timer (Timer): How long the question waits, started here

        Returns:
            bool: If there is one

        Raises:
            NeedPlayerError: If nobody answers it
        """
        if not hasattr(self.device, 'app_process_alive') or not hasattr(self.device, 'app_current'):
            return False
        package = self.device.app_current()
        if not is_system_question_package(package) or not self.device.app_process_alive():
            return False
        if not timer.started():
            logger.info(f'{package} asks something in front of the game, wait')
            timer.start()
        if timer.reached():
            save_frame(self.device.image, 'login', 'system_question', keep=30)
            raise NeedPlayerError('system_question', f'{package} asks something in front of the game, please answer it')
        # The player may need the time
        self.device.stuck_record_clear()
        return True

    def _has_bright_sdk_modal(self) -> bool:
        img = getattr(self.device, 'image', None)
        if img is None or getattr(img, 'ndim', 0) < 3 or img.shape[0] < 540 or img.shape[1] < 920:
            return False
        return float(img[180:540, 360:920].mean()) >= 110.0

    def _sdk_screen_changed(self):
        """
        Returns:
            bool: If the screen is another one than at the last read of handle_channel_sdk_login(), which found nothing
                to press on it. A sign-in page is counted over several reads, SDK_SCREEN_SECONDS is for a change too
                small to see here
        """
        image = getattr(self.device, 'image', None)
        if image is None or getattr(image, 'ndim', 0) < 3:
            return True
        now = time.time()
        screen = cv2.resize(rgb2luma(image), (64, 36), interpolation=cv2.INTER_AREA).astype(np.int16)
        last = self._sdk_screen
        if last is not None and last.shape == screen.shape and not self._sdk_unauth_frames \
                and now - self._sdk_screen_time < SDK_SCREEN_SECONDS and np.abs(screen - last).mean() < 3:
            return False
        self._sdk_screen, self._sdk_screen_time = screen, now
        return True

    def _should_run_channel_sdk_ocr(self, on_title: bool) -> bool:
        """
        Gate expensive full-screen `OCR_CHANNEL_SDK.detect_and_ocr` so dark splash / epilepsy warning /
        Manjuu logo frames on Official clients skip 3s+ CPU OCR spikes while keeping full B服 SDK and
        bright agreement modal detection.
        """
        if on_title:
            return True
        if hasattr(self.device, 'is_channel_sdk_focused') and self.device.is_channel_sdk_focused():
            return True
        pkg = str(getattr(self.device, 'package', '') or '').lower()
        if 'bilibili' in pkg or pkg.endswith('.bili'):
            return True
        img = getattr(self.device, 'image', None)
        if img is None or getattr(img, 'ndim', 0) < 3 or img.shape[0] < 540 or img.shape[1] < 920:
            return True
        # User Agreement / age-rating modal cards render a bright dialog panel in center screen
        return self._has_bright_sdk_modal()

    def check_before_restart(self):
        """
        A planned restart may find a dialog no task has looked at yet

        Raises:
            NeedPlayerError: If the game reports the client in it, there is no restart then
            OtherDeviceError: If the account logged in on another device and nobody has waited for the player yet
        """
        try:
            if not self.device.app_is_running():
                return
            self.device.screenshot()
            found = find_client_check([], last_image=self.device.image)
        except TaskStop:
            raise
        except Exception as e:
            if isinstance(e, NeedPlayerError) and e.key in ('client_check', 'account_banned'):
                raise
            if isinstance(e, OtherDeviceError) and not self._other_device_waited():
                raise
            # Whatever else is wrong with the game, the restart comes next
            logger.info(f'Screen not looked at before the restart: {type(e).__name__}: {e}')
            return
        if found is None:
            return
        if isinstance(found[0], OtherDeviceError) and self._other_device_waited():
            # Not to be found again after the restart
            self.device.screenshot_deque.clear()
            return
        raise found[0]

    def _other_device_waited(self):
        """
        Returns:
            bool: If this restart ends the wait for the player on another device, or the player runs it on its own
        """
        if getattr(self.config, 'single_task', False):
            return True
        entry = PauseRecord(self.config).get('RestartGame')
        return entry is not None and entry.reason == 'other_device'

    @alasio_task('RestartGame')
    def restart_game(self):
        self.check_before_restart()
        self.app_restart()
        # A map a crashed run left at a map level of its own goes back (tasks/trial/level.py)
        from tasks.trial.level import map_level_restore_pending
        map_level_restore_pending(self.config, self.device)
        # The game day starts at 04:00, restart then to pick up the rewards of the new day
        self.config.task_delay(server_update='04:00')

    @alasio_task('RestartDevice')
    def restart_device(self):
        logger.info('Reconnect device')
        if hasattr(self.device, 'reconnect'):
            self.device.reconnect()
        else:
            self.device.adb_reconnect()
        self.config.task_delay(server_update='04:00')

    @alasio_task('StopGame')
    def stop_game(self):
        self.app_stop()

    @alasio_task('StopDevice')
    def stop_device(self):
        # APC does not manage the emulator process, stopping the game is what it can do
        self.app_stop()

    @alasio_task('GotoMain')
    def goto_main(self):
        self.ui_goto_main()
