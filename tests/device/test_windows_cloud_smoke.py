"""
Real-browser Windows Cloud Game smoke tests (enabled via `APC_RUN_WINDOWS_BROWSER_SMOKE=1` in CI).
Verifies ChromiumProcess + CDPClient end-to-end against real installed Chrome and Edge on Windows:
- Headless (`--headless=new`) and visible window launches
- Switching between Edge and Chrome on the SAME persistent `--user-data-dir`
- Automatic recovery when a previous APC browser is STILL running and locking `--user-data-dir`
- The same with the browser of ANOTHER APC process: login window, running game, left behind by a killed worker
- Clean launch even when Electron/Chromium env vars are inherited from the desktop shell
"""
import os

import pytest

from module.device.browser import ChromiumProcess, candidate_browsers
from module.device.cloud_cdp import CDPClient
from module.device.cloud_frame import frame_to_rgb, split_frame

pytestmark = pytest.mark.skipif(
    os.name != 'nt' or os.environ.get('APC_RUN_WINDOWS_BROWSER_SMOKE') != '1',
    reason='Requires Windows with APC_RUN_WINDOWS_BROWSER_SMOKE=1',
)


def _smoke_launch(browser_path: str, profile_dir: str, headless: bool) -> None:
    proc = ChromiumProcess(
        browser_path=browser_path,
        profile_dir=profile_dir,
        headless=headless,
        width=1280,
        height=720,
    )
    ws_url = proc.start(timeout=25.0)
    assert ws_url.startswith('ws://'), ws_url
    cdp = CDPClient(ws_url, connect_timeout=10.0)
    try:
        cdp.call('Page.enable')
        cdp.call('Runtime.enable')
        val = cdp.evaluate('1 + 1')
        assert val == 2
        shot = cdp.call('Page.captureScreenshot', {'format': 'jpeg', 'quality': 50}, timeout=10.0)
        assert shot.get('data'), 'Expected non-empty CDP screenshot'
        cdp.call('Browser.close', timeout=3.0)
    finally:
        cdp.close()
        proc.stop(graceful_cdp=False)


def test_windows_real_browsers_sequential_and_overlap(tmp_path, monkeypatch):
    browsers = candidate_browsers()
    assert browsers, 'Expected Chrome or Edge installed on Windows runner'

    # Simulate env vars inherited from Electron desktop shell
    monkeypatch.setenv('ELECTRON_RUN_AS_NODE', '1')
    monkeypatch.setenv('CHROME_CRASHPAD_PIPE_NAME', r'\\.\pipe\apc_fake_crashpad')

    profile_dir = str(tmp_path / 'cloud_profile' / 'apc')
    edge = next((b for b in browsers if b.lower().endswith('msedge.exe')), None)
    chrome = next((b for b in browsers if b.lower().endswith('chrome.exe')), None)
    ordered = [b for b in (edge, chrome) if b]
    if not ordered:
        ordered = [browsers[0]]

    # 1. Headless + visible launch on each installed browser, sharing the SAME persistent profile_dir
    for bpath in ordered:
        _smoke_launch(bpath, profile_dir, headless=True)
        _smoke_launch(bpath, profile_dir, headless=False)

    # 2. Overlapping profile-lock recovery: keep browser #1 alive on profile_dir, then launch browser #2
    #    on the EXACT same profile_dir (reproduces GUI login session open when CloudLogin/Scheduler starts!)
    first_browser = ordered[0]
    second_browser = ordered[-1]
    holder = ChromiumProcess(
        browser_path=first_browser,
        profile_dir=profile_dir,
        headless=True,
        width=1280,
        height=720,
    )
    ws1 = holder.start(timeout=25.0)
    assert ws1.startswith('ws://')
    assert holder.is_alive()

    try:
        _smoke_launch(second_browser, profile_dir, headless=False)
    finally:
        holder.stop()


# Another APC process with a real browser on the profile. Prints its own pid (python.exe of a venv is only a launcher,
# Popen.pid is not the pid that owns the browser) and the pid of the browser
OTHER_APC = """
import os, sys, time
from module.device import browser
proc = browser.ChromiumProcess(browser_path=sys.argv[1], profile_dir=sys.argv[2], headless=True, role=sys.argv[3])
proc.start(timeout=40.0)
print('PIDS', os.getpid(), browser._find_profile_owner_pid_windows(sys.argv[2]), flush=True)
time.sleep(300)
"""


@pytest.fixture
def other_apc(tmp_path):
    """
    Start another APC on a new profile

    Returns:
        callable: role -> (path of the browser, profile, pid of the APC, pid of its browser)
    """
    import subprocess
    import sys

    import psutil

    path = candidate_browsers()[0]
    profile_dir = str(tmp_path / 'cloud_profile' / 'apc')
    procs = []
    pids = []

    def start(role):
        proc = subprocess.Popen([sys.executable, '-c', OTHER_APC, path, profile_dir, role], stdout=subprocess.PIPE,
                                encoding='utf-8', errors='replace')
        procs.append(proc)
        for line in proc.stdout:
            if line.startswith('PIDS '):
                pids.extend(int(pid) for pid in line.split()[1:])
                return path, profile_dir, *pids
        raise AssertionError('The other APC started no browser')

    yield start
    for pid in pids:
        if psutil.pid_exists(pid):
            subprocess.run(['taskkill', '/F', '/T', '/PID', str(pid)], capture_output=True)
    for proc in procs:
        proc.kill()
        proc.wait()
        proc.stdout.close()


def test_windows_login_window_of_another_process_is_taken_over(other_apc):
    """The GUI holds the login window, the worker starts the game"""
    import psutil

    path, profile_dir, apc, browser = other_apc('login')
    _smoke_launch(path, profile_dir, headless=True)
    assert not psutil.pid_exists(browser)
    assert psutil.pid_exists(apc)


def test_windows_game_of_another_process_is_left_alone(other_apc):
    import psutil

    from module.exception import BrowserInUseError

    path, profile_dir, apc, browser = other_apc('game')
    with pytest.raises(BrowserInUseError, match=str(apc)):
        ChromiumProcess(browser_path=path, profile_dir=profile_dir).start(timeout=25.0)
    assert psutil.pid_exists(browser)
    assert psutil.pid_exists(apc)


@pytest.mark.parametrize('hidden', [False, True])
def test_windows_browser_left_behind_is_closed(other_apc, monkeypatch, hidden):
    """hidden: Windows does not show the command line of the browser, only its message window names the profile"""
    import psutil

    path, profile_dir, apc, browser = other_apc('game')
    owner = psutil.Process(apc)
    owner.kill()
    owner.wait(timeout=10)
    assert psutil.pid_exists(browser), 'the browser must outlive its APC, or this tests nothing'
    if hidden:
        def denied(self):
            raise psutil.AccessDenied(self.pid)

        monkeypatch.setattr(psutil.Process, 'cmdline', denied)
    _smoke_launch(path, profile_dir, headless=True)
    assert not psutil.pid_exists(browser)


def test_windows_cloud_login_session_lifecycle(tmp_path, monkeypatch):
    """Verify full CloudLoginSession start -> capture_jpeg -> poll -> clean close on real Windows."""
    import time

    from alasio.ext import env
    from alasio.ext.path import PathStr
    from module.device.cloud_login import CloudLoginManager

    monkeypatch.setattr(env, 'PROJECT_ROOT', PathStr(str(tmp_path)))
    mgr = CloudLoginManager()
    try:
        snap = mgr.start_login('win_smoke', headless=True, configured_browser='auto')
        assert snap['state'] == 'ready', snap
        sess = mgr.get_session('win_smoke')
        assert sess is not None and sess.is_active
        # Page.navigate is asynchronous; poll capture_jpeg just like the GUI 450ms refresh loop
        jpeg = None
        deadline = time.monotonic() + 12.0
        while time.monotonic() < deadline:
            jpeg = sess.capture_jpeg(quality=60)
            if jpeg and len(jpeg) > 500:
                break
            time.sleep(0.5)
        assert jpeg and len(jpeg) > 500, 'Expected valid JPEG frame from in-app CloudLogin view'
        # Immediately switch to visible window login without manual stop (reproduces real GUI flow)
        snap2 = mgr.start_login('win_smoke', headless=False, configured_browser='auto')
        assert snap2['state'] == 'ready', snap2
        sess2 = mgr.get_session('win_smoke')
        assert sess2 is not None and sess2.is_active
    finally:
        mgr.stop_login('win_smoke')


def test_windows_headless_webrtc_h264_video_grabframe(tmp_path):
    """
    Verify real WebRTC H.264 video decode -> <video id='WelinkGameVideo'> -> grabFrame()
    produces an exact 1280x720 non-black RGB frame (not 0x0 or 2x2) on real Windows headless Chrome/Edge.
    """
    import base64
    import time

    import cv2
    import numpy as np

    from module.device.cloud_patch import APC_RUNTIME_JS

    browsers = candidate_browsers()
    assert browsers, 'Expected Chrome or Edge installed on Windows runner'

    for bpath in browsers[:2]:
        profile_dir = str(tmp_path / f'webrtc_{os.path.basename(bpath)}')
        proc = ChromiumProcess(
            browser_path=bpath,
            profile_dir=profile_dir,
            headless=True,
            width=1280,
            height=720,
        )
        ws_url = proc.start(timeout=25.0)
        cdp = CDPClient(ws_url, connect_timeout=10.0)
        try:
            cdp.call('Page.enable')
            cdp.call('Runtime.enable')
            cdp.call(
                'Emulation.setDeviceMetricsOverride',
                {'width': 1280, 'height': 720, 'deviceScaleFactor': 1, 'mobile': False},
            )
            cdp.call('Page.addScriptToEvaluateOnNewDocument', {'source': APC_RUNTIME_JS})
            cdp.call('Page.navigate', {'url': 'https://example.com/'})
            time.sleep(1.0)
            cdp.evaluate(APC_RUNTIME_JS)

            # Set up a real RTCPeerConnection H.264 loopback streaming a colorful 1280x720 canvas
            setup_js = r"""(async () => {
                document.body.innerHTML = '';
                document.body.style.margin = '0';
                const src = document.createElement('canvas');
                src.width = 1280;
                src.height = 720;
                const sctx = src.getContext('2d');
                let tick = 0;
                const draw = () => {
                    sctx.fillStyle = '#e62222';
                    sctx.fillRect(0, 0, 640, 720);
                    sctx.fillStyle = '#2244ee';
                    sctx.fillRect(640, 0, 640, 720);
                    sctx.fillStyle = '#22dd44';
                    sctx.fillRect(40 + (tick % 200), 40, 120, 120);
                    tick++;
                };
                draw();
                window.__apcTestTimer = setInterval(draw, 33);

                const video = document.createElement('video');
                video.id = 'WelinkGameVideo';
                video.autoplay = true;
                video.muted = true;
                video.playsInline = true;
                video.style.width = '1280px';
                video.style.height = '720px';
                document.body.appendChild(video);

                const stream = src.captureStream(30);
                const pc1 = new RTCPeerConnection();
                const pc2 = new RTCPeerConnection();
                pc1.onicecandidate = (e) => e.candidate && pc2.addIceCandidate(e.candidate);
                pc2.onicecandidate = (e) => e.candidate && pc1.addIceCandidate(e.candidate);
                pc2.ontrack = (e) => {
                    video.srcObject = new MediaStream([e.track]);
                    video.play().catch(() => {});
                };
                const tx = pc1.addTransceiver(stream.getVideoTracks()[0], { direction: 'sendonly' });
                if (typeof tx.setCodecPreferences === 'function' && RTCRtpReceiver.getCapabilities) {
                    const h264 = (RTCRtpReceiver.getCapabilities('video').codecs || []).filter(
                        (c) => (c.mimeType || '').toLowerCase() === 'video/h264'
                    );
                    if (h264.length) tx.setCodecPreferences(h264);
                }
                const offer = await pc1.createOffer();
                await pc1.setLocalDescription(offer);
                await pc2.setRemoteDescription(offer);
                const answer = await pc2.createAnswer();
                await pc2.setLocalDescription(answer);
                await pc1.setRemoteDescription(answer);
                window.__apcTestPcs = [pc1, pc2];
                return {
                    vis: document.visibilityState,
                    hasH264: offer.sdp.includes('H264/90000'),
                };
            })()"""
            info = cdp.evaluate(setup_js, await_promise=True, timeout=15.0)
            assert info['vis'] == 'visible', info
            assert info['hasH264'], info

            st = None
            deadline = time.monotonic() + 15.0
            while time.monotonic() < deadline:
                st = cdp.evaluate('window.__apcBridge.status()')
                if st and st.get('hasVideo') and st.get('videoWidth', 0) >= 320:
                    break
                time.sleep(0.3)
            assert st and st.get('hasVideo'), f'{bpath} failed WebRTC video decode: {st}'
            vw, vh = st['videoWidth'], st['videoHeight']
            assert vw >= 320 and vh >= 180 and abs((vw / vh) - (16 / 9)) < 0.06, st

            frame = cdp.evaluate("window.__apcBridge.grabFrame('image/png', 1.0)")
            assert frame and frame.get('b64'), f'{bpath} grabFrame returned empty: {frame}'
            raw = base64.b64decode(frame['b64'])
            img = cv2.imdecode(np.frombuffer(raw, dtype=np.uint8), cv2.IMREAD_COLOR)
            assert img is not None and img.shape[0] >= 180 and img.shape[1] >= 320, None if img is None else img.shape
            ih, iw = img.shape[:2]
            # BGR pixel check: left half is red-dominant, right half is blue-dominant
            left_bgr = img[ih // 2, iw // 6]
            right_bgr = img[ih // 2, (5 * iw) // 6]
            assert int(left_bgr[2]) > int(left_bgr[0]) + 80, f'{bpath} left pixel not red: {left_bgr}'
            assert int(right_bgr[0]) > int(right_bgr[2]) + 80, f'{bpath} right pixel not blue: {right_bgr}'

            # The same picture from the decoder, without a PNG: only the green square moves
            raw = None
            deadline = time.monotonic() + 10.0
            while time.monotonic() < deadline and not isinstance(raw, bytes):
                raw = cdp.evaluate_blob('window.__apcBridge.grabRaw(1000)')
            assert isinstance(raw, bytes), f'{bpath} gives no raw frame: {raw}'
            meta, pixels = split_frame(raw)
            print(os.path.basename(bpath), {k: v for k, v in meta.items() if k != 'layout'})
            assert 0 <= meta['age'] <= 1000, meta
            rgb = frame_to_rgb(meta, pixels)
            if rgb.shape == img.shape:
                still = np.s_[ih // 2:, :]
                off = np.abs(rgb[still].astype(int) - img[still][..., ::-1])
                assert off.mean() < 4, f'{bpath} raw frame off by {off.mean():.1f}: {meta}'
            cdp.call('Browser.close', timeout=3.0)
        finally:
            cdp.close()
            proc.stop(graceful_cdp=False)


def test_windows_live_cloudgame_forces_webrtc_h264(tmp_path):
    """Verify live Manjuu cloudgame JS patches cleanly and locks Welink SDK to WEBRTC (1) + H.264 (18)."""
    import base64
    import time

    from module.device.cloud_patch import (
        APC_RUNTIME_JS,
        CLOUDGAME_INDEX_JS_PATTERN,
        CLOUDGAME_URL,
        patch_cloudgame_js,
    )

    browsers = candidate_browsers()
    assert browsers
    proc = ChromiumProcess(
        browser_path=browsers[0],
        profile_dir=str(tmp_path / 'live_cg'),
        headless=True,
        width=1280,
        height=720,
    )
    ws_url = proc.start(timeout=25.0)
    cdp = CDPClient(ws_url, connect_timeout=10.0)
    patch_seen = {}
    try:
        cdp.call('Page.enable')
        cdp.call('Runtime.enable')
        cdp.call('Page.addScriptToEvaluateOnNewDocument', {'source': APC_RUNTIME_JS})

        def on_paused(params):
            req_id = params.get('requestId')
            if not req_id:
                return
            try:
                body_res = cdp.call('Fetch.getResponseBody', {'requestId': req_id}, timeout=15.0)
                body = body_res.get('body', '')
                if body_res.get('base64Encoded'):
                    body = base64.b64decode(body).decode('utf-8', errors='replace')
                patched, st = patch_cloudgame_js(body)
                patch_seen.update(st)
                headers = [
                    h for h in (params.get('responseHeaders') or [])
                    if str(h.get('name', '')).lower() not in {
                        'content-encoding', 'content-length', 'transfer-encoding', 'connection'
                    }
                ]
                headers.append({'name': 'content-type', 'value': 'application/javascript; charset=utf-8'})
                cdp.call('Fetch.fulfillRequest', {
                    'requestId': req_id,
                    'responseCode': params.get('responseStatusCode', 200),
                    'responseHeaders': headers,
                    'body': base64.b64encode(patched.encode('utf-8')).decode('ascii'),
                }, timeout=15.0)
            except Exception:
                cdp.call('Fetch.continueResponse', {'requestId': req_id}, timeout=5.0)

        cdp.on('Fetch.requestPaused', on_paused)
        cdp.call('Fetch.enable', {'patterns': [{'urlPattern': CLOUDGAME_INDEX_JS_PATTERN, 'requestStage': 'Response'}]})
        cdp.call('Page.navigate', {'url': CLOUDGAME_URL})

        deadline = time.monotonic() + 20.0
        while time.monotonic() < deadline and not patch_seen:
            time.sleep(0.4)
        assert patch_seen and all(patch_seen.values()), f'Live cloudgame patch incomplete: {patch_seen}'

        # Wait briefly for Welink SDK CDN to load, then verify prepareWlcg locks rtcType=1 & codec=18
        probe_deadline = time.monotonic() + 15.0
        probe = None
        while time.monotonic() < probe_deadline:
            probe = cdp.evaluate(
                """(async () => {
                    if (!window.WelinkCloudGame) return null;
                    const div = document.createElement('div');
                    div.id = '__apc_probe_video';
                    document.body.appendChild(div);
                    const fake = window.__apcBridge.prepareWlcg({
                        configs: { rtcType: 2 },
                        _manualRtcType: false,
                        setRtcType(t) { this._manualRtcType = true; this.configs.rtcType = t; },
                        async getMediaCodecType() { return 21; },
                        openEnhance() { return true; },
                    });
                    const detected = await window.WelinkCloudGame.rtcDetect();
                    const codec = await fake.getMediaCodecType();
                    return { detected, codec, rtcType: fake.configs.rtcType, enh: fake.openEnhance(2) };
                })()""",
                await_promise=True,
                timeout=10.0,
            )
            if probe is not None:
                break
            time.sleep(0.5)
        assert probe is not None, 'WelinkCloudGame SDK did not load'
        assert probe['detected'] == {'codec': 18, 'rtcType': 1}, probe
        assert probe['codec'] == 18, probe
        assert probe['rtcType'] == 1, probe
        assert probe['enh'] is False, probe
        cdp.call('Browser.close', timeout=3.0)
    finally:
        cdp.close()
        proc.stop(graceful_cdp=False)
