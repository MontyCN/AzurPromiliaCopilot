import time

from alasio.base.scheduler.task_entry import alasio_task
from alasio.logger import logger

from module.device.browser import read_session_meta, resolve_browser_candidates
from module.device.cloud_login import CloudLoginSession
from module.exception import NeedPlayerError


class CloudLogin:
    """
    CLI / Tool helper for 《云·蓝色星原》 Web Cloud Game login:
    opens a visible browser window using this config's persistent profile, waits until
    the user completes login on the official cloud game page, saves summary metadata,
    and closes the browser cleanly.
    """

    LOGIN_TIMEOUT = 300.0

    def __init__(self, config, device=None):
        self.config = config
        self.device = device

    @alasio_task('CloudLogin')
    def run(self):
        logger.hr('Cloud login', level=1)
        provider = str(getattr(self.config.CloudGame, 'Provider', 'official') or 'official').strip().lower()
        custom_url = str(getattr(self.config.CloudGame, 'CustomUrl', '') or '')
        logger.attr('CloudProvider', provider)

        if provider == 'bilibili':
            from module.device.bili_cloud import BiliCloudLoginSession, render_qr_ascii
            sess = BiliCloudLoginSession(config_name=self.config.config_name, headless=True)
            snap = sess.start()
            qr_url = snap.get('qr_url') or ''
            logger.info('Please scan the QR code below with the Bilibili mobile App and confirm login:')
            if qr_url:
                logger.info(f'QR URL: {qr_url}')
                try:
                    logger.info('\n' + render_qr_ascii(qr_url))
                except Exception:
                    pass
        else:
            candidates = resolve_browser_candidates(getattr(self.config.CloudGame, 'BrowserPath', 'auto'))
            logger.attr('Browser', candidates[0])
            logger.info('Opening Cloud Game login window; complete sign-in in the browser window...')

            sess = None
            last_err: Exception | None = None
            for idx, browser_path in enumerate(candidates):
                candidate = CloudLoginSession(
                    config_name=self.config.config_name,
                    browser_path=browser_path,
                    headless=False,
                    provider=provider,
                    custom_url=custom_url,
                )
                try:
                    candidate.start()
                    sess = candidate
                    break
                except Exception as e:
                    last_err = e
                    logger.warning(f'CloudLogin browser launch failed ({browser_path}): {type(e).__name__}: {e}')
                    candidate.close()
                    if idx + 1 < len(candidates):
                        logger.info(f'Retrying CloudLogin with fallback browser: {candidates[idx + 1]}')
                        continue
                    raise
            if sess is None:
                raise last_err if last_err is not None else RuntimeError('Failed to launch CloudLogin browser')

        try:
            deadline = time.monotonic() + self.LOGIN_TIMEOUT
            while time.monotonic() < deadline:
                if self.config.task_switched():
                    logger.info('Cloud login cancelled by stop request')
                    return
                snap = sess.poll_login(auto_open_dialog=False)
                if snap['state'] == 'logged_in':
                    meta = read_session_meta(self.config.config_name)
                    logger.attr('CloudAccount', meta.get('uid_masked') or 'logged in')
                    if meta.get('unlimited_card'):
                        logger.attr('UnlimitedCard', f'{meta.get("unlimited_days", 0)}d')
                    logger.attr(
                        'CloudMinutes',
                        f'free={meta.get("free_minutes", 0)}, paid={meta.get("paid_minutes", 0)}',
                    )
                    logger.info('Cloud game login credentials saved persistently')
                    return
                if snap['state'] in ('closed', 'error'):
                    raise NeedPlayerError('cloud_login', f'Cloud login did not complete: {snap.get("message")}')
                time.sleep(1.0)
            raise NeedPlayerError('cloud_login', 'Cloud login timed out after 5 minutes')
        finally:
            sess.close()
