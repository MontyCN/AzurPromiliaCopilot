"""
APC mod HTTP API routes mounted under `/api/mod/apc` by the Alasio backend.
Protected automatically by Alasio's DeploymentGateMiddleware (same auth/electron gate as `/api`).
"""
import re

import anyio
from starlette import status
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from alasio.ext.starapi.param import HTTPExceptionJson
from alasio.ext.starapi.router import APIRouter
from alasio.logger import logger

from module.device.cloud_login import CLOUD_LOGIN_MANAGER

router = APIRouter('/cloud')

_CONFIG_NAME_RE = re.compile(r'^[A-Za-z0-9._-]{1,64}$')


def _validate_config_name(name: str) -> str:
    raw = str(name or '').strip()
    if not _CONFIG_NAME_RE.match(raw):
        raise HTTPExceptionJson(status.HTTP_400_BAD_REQUEST, err='INVALID_CONFIG', data={'config': raw})
    return raw


def _read_config_cloud_settings(config_name: str) -> tuple[str, str, str, str]:
    """Read `(platform, browser_path, provider, custom_url)` from the config DB without spawning a worker."""
    try:
        from module.config.config import Config
        cfg = Config(config_name)
        platform = str(getattr(cfg.Game, 'Platform', 'android') or 'android')
        browser_path = str(getattr(cfg.CloudGame, 'BrowserPath', 'auto') or 'auto')
        provider = str(getattr(cfg.CloudGame, 'Provider', 'official') or 'official')
        custom_url = str(getattr(cfg.CloudGame, 'CustomUrl', '') or '')
        return platform, browser_path, provider, custom_url
    except Exception:
        return 'android', 'auto', 'official', ''


def _unpack_cloud_settings(raw) -> tuple[str, str, str, str]:
    """Normalize 2-tuple `(platform, browser)` or 4-tuple `(platform, browser, provider, custom_url)`."""
    if isinstance(raw, (tuple, list)):
        if len(raw) >= 4:
            return str(raw[0]), str(raw[1]), str(raw[2]), str(raw[3])
        if len(raw) == 2:
            return str(raw[0]), str(raw[1]), 'official', ''
    return 'android', 'auto', 'official', ''


def _assert_worker_idle(config_name: str) -> None:
    """Prevent two Chromium processes from locking the same `--user-data-dir`."""
    from alasio.backend.topic._worker import BACKEND_WORKER_MANAGER
    worker = BACKEND_WORKER_MANAGER.state.get(config_name)
    # Every other state has a process that may hold the browser: a scheduler that waits for its next task, too
    if worker is not None and worker.state not in ('idle', 'error'):
        raise HTTPExceptionJson(
            status.HTTP_409_CONFLICT,
            err='WORKER_RUNNING',
            data={'message': 'Stop the running scheduler or tool for this config before managing Cloud Login'},
        )


async def _json_body(request: Request) -> dict:
    try:
        data = await request.json()
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


@router.get('/status')
async def cloud_status(request: Request):
    config_name = _validate_config_name(request.query_params.get('config', ''))
    raw = await anyio.to_thread.run_sync(_read_config_cloud_settings, config_name)
    platform, browser_path, provider, custom_url = _unpack_cloud_settings(raw)
    data = await anyio.to_thread.run_sync(
        CLOUD_LOGIN_MANAGER.get_status, config_name, browser_path, provider, custom_url
    )
    data['platform'] = platform
    return JSONResponse(data)


@router.post('/platform')
async def cloud_set_platform(request: Request):
    body = await _json_body(request)
    config_name = _validate_config_name(body.get('config', ''))
    platform = str(body.get('platform', 'cloud_web'))
    if platform not in ('android', 'cloud_web'):
        raise HTTPExceptionJson(status.HTTP_400_BAD_REQUEST, err='INVALID_PLATFORM')

    def _set():
        from module.config.config import Config
        cfg = Config(config_name)
        cfg.Game.Platform = platform
        return str(cfg.Game.Platform)

    saved = await anyio.to_thread.run_sync(_set)
    return JSONResponse({'config_name': config_name, 'platform': saved})


@router.post('/login/start')
async def cloud_login_start(request: Request):
    body = await _json_body(request)
    config_name = _validate_config_name(body.get('config', ''))
    headless = bool(body.get('headless', True))
    _assert_worker_idle(config_name)
    raw = await anyio.to_thread.run_sync(_read_config_cloud_settings, config_name)
    _, browser_path, provider, custom_url = _unpack_cloud_settings(raw)
    try:
        sess = await anyio.to_thread.run_sync(
            CLOUD_LOGIN_MANAGER.start_login, config_name, headless, browser_path, provider, custom_url
        )
    except Exception as e:
        logger.error(f'Cloud login start failed ({config_name}, headless={headless}): {type(e).__name__}: {e}')
        raise HTTPExceptionJson(status.HTTP_400_BAD_REQUEST, err='CLOUD_LOGIN_START_FAILED', data={'message': str(e)})
    return JSONResponse(sess)


@router.post('/login/stop')
async def cloud_login_stop(request: Request):
    body = await _json_body(request)
    config_name = _validate_config_name(body.get('config', ''))
    res = await anyio.to_thread.run_sync(CLOUD_LOGIN_MANAGER.stop_login, config_name)
    return JSONResponse(res)


@router.post('/verify')
async def cloud_verify(request: Request):
    body = await _json_body(request)
    config_name = _validate_config_name(body.get('config', ''))
    _assert_worker_idle(config_name)
    raw = await anyio.to_thread.run_sync(_read_config_cloud_settings, config_name)
    platform, browser_path, provider, custom_url = _unpack_cloud_settings(raw)
    try:
        res = await anyio.to_thread.run_sync(
            CLOUD_LOGIN_MANAGER.verify_saved_session, config_name, browser_path, provider, custom_url
        )
    except Exception as e:
        logger.error(f'Cloud session verify failed ({config_name}): {type(e).__name__}: {e}')
        raise HTTPExceptionJson(status.HTTP_400_BAD_REQUEST, err='CLOUD_VERIFY_FAILED', data={'message': str(e)})
    res['platform'] = platform
    return JSONResponse(res)


@router.post('/logout')
async def cloud_logout(request: Request):
    body = await _json_body(request)
    config_name = _validate_config_name(body.get('config', ''))
    _assert_worker_idle(config_name)
    raw = await anyio.to_thread.run_sync(_read_config_cloud_settings, config_name)
    platform, browser_path, provider, custom_url = _unpack_cloud_settings(raw)
    res = await anyio.to_thread.run_sync(
        CLOUD_LOGIN_MANAGER.logout, config_name, browser_path, provider, custom_url
    )
    res['platform'] = platform
    return JSONResponse(res)


@router.get('/screen')
async def cloud_screen(request: Request):
    config_name = _validate_config_name(request.query_params.get('config', ''))
    sess = CLOUD_LOGIN_MANAGER.get_session(config_name)
    if sess is None or not sess.is_active:
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    jpeg = await anyio.to_thread.run_sync(sess.capture_jpeg, 80)
    if not jpeg:
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    return Response(
        content=jpeg,
        media_type='image/jpeg',
        headers={'Cache-Control': 'no-store, no-cache, must-revalidate'},
    )


@router.post('/input/mouse')
async def cloud_input_mouse(request: Request):
    body = await _json_body(request)
    config_name = _validate_config_name(body.get('config', ''))
    sess = CLOUD_LOGIN_MANAGER.get_session(config_name)
    if sess is None or not sess.is_active:
        raise HTTPExceptionJson(status.HTTP_409_CONFLICT, err='NO_LOGIN_SESSION')
    await anyio.to_thread.run_sync(
        sess.send_mouse,
        str(body.get('type', 'mousePressed')),
        float(body.get('x', 0)),
        float(body.get('y', 0)),
        str(body.get('button', 'left')),
        int(body.get('clickCount', 1)),
    )
    return JSONResponse({'ok': True})


@router.post('/input/text')
async def cloud_input_text(request: Request):
    body = await _json_body(request)
    config_name = _validate_config_name(body.get('config', ''))
    sess = CLOUD_LOGIN_MANAGER.get_session(config_name)
    if sess is None or not sess.is_active:
        raise HTTPExceptionJson(status.HTTP_409_CONFLICT, err='NO_LOGIN_SESSION')
    text = str(body.get('text', ''))
    key = str(body.get('key', ''))
    if text:
        await anyio.to_thread.run_sync(sess.send_text, text)
    elif key:
        await anyio.to_thread.run_sync(sess.send_key, key)
    return JSONResponse({'ok': True})


@router.post('/login/sms_send')
async def cloud_sms_send(request: Request):
    body = await _json_body(request)
    config_name = _validate_config_name(body.get('config', ''))
    phone = str(body.get('phone', ''))
    sess = CLOUD_LOGIN_MANAGER.get_session(config_name)
    if sess is None or not sess.is_active:
        raise HTTPExceptionJson(status.HTTP_409_CONFLICT, err='NO_LOGIN_SESSION')
    try:
        res = await anyio.to_thread.run_sync(sess.fill_phone_and_send_sms, phone)
    except ValueError as e:
        raise HTTPExceptionJson(status.HTTP_400_BAD_REQUEST, err='INVALID_PHONE', data={'message': str(e)})
    return JSONResponse(res)


@router.post('/login/sms_submit')
async def cloud_sms_submit(request: Request):
    body = await _json_body(request)
    config_name = _validate_config_name(body.get('config', ''))
    code = str(body.get('code', ''))
    sess = CLOUD_LOGIN_MANAGER.get_session(config_name)
    if sess is None or not sess.is_active:
        raise HTTPExceptionJson(status.HTTP_409_CONFLICT, err='NO_LOGIN_SESSION')
    try:
        res = await anyio.to_thread.run_sync(sess.submit_sms_code, code)
    except ValueError as e:
        raise HTTPExceptionJson(status.HTTP_400_BAD_REQUEST, err='INVALID_CODE', data={'message': str(e)})
    return JSONResponse(res)


def get_routers():
    """Hook discovered by Alasio backend (`create_app`) to mount mod routers under `/api/mod/<mod>`."""
    from module.gui.config_transfer import router as transfer_router
    from module.gui.update_watch import UPDATE_WATCH

    UPDATE_WATCH.start()
    return [router, transfer_router]


def shutdown():
    """Close any open interactive Cloud Login browser sessions when the backend exits."""
    from module.gui.update_watch import UPDATE_WATCH

    UPDATE_WATCH.stop()
    with CLOUD_LOGIN_MANAGER._lock:
        sessions = list(CLOUD_LOGIN_MANAGER._sessions.values())
        CLOUD_LOGIN_MANAGER._sessions.clear()
    for sess in sessions:
        try:
            sess.close()
        except Exception:
            pass
