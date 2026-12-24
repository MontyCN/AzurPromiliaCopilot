"""
The raw frame of the cloud game: page header + planes -> RGB, and when the PNG of the page takes over
"""
import base64
import collections
import json
from unittest.mock import MagicMock

import numpy as np
import pytest

from alasio.base.timer import Timer

from module.device import cloud_web
from module.device.cloud_cdp import CDPClient, CDPClosedError, CDPError
from module.device.cloud_frame import RawFrameError, frame_to_rgb, split_frame
from module.device.cloud_web import CloudWebDevice
from module.exception import GameNotRunningError

# BT.709 with limited range: the bars of a test picture as every table gives them
BARS = {
    (255, 255, 255): (235, 128, 128),
    (0, 0, 0): (16, 128, 128),
    (255, 0, 0): (63, 102, 240),
    (0, 255, 0): (173, 42, 26),
    (0, 0, 255): (32, 240, 118),
}


def page_frame(colour=(63, 102, 240), w=1280, h=720, form='I420', pad=0, **meta):
    """What grabRaw() gives for a picture of one colour"""
    half_w, half_h = (w + 1) // 2, (h + 1) // 2
    luma = np.full((h, w + pad), colour[0], np.uint8)
    if form == 'I420':
        planes = [luma, *(np.full((half_h, half_w + pad), c, np.uint8) for c in colour[1:])]
    else:
        chroma = np.zeros((half_h, 2 * half_w + pad), np.uint8)
        chroma[:, 0:2 * half_w:2], chroma[:, 1:2 * half_w:2] = colour[1:]
        planes = [luma, chroma]
    layout, offset = [], 0
    for plane in planes:
        layout.append([offset, plane.shape[1]])
        offset += plane.size
    meta = {'format': form, 'w': w, 'h': h, 'bytes': offset, 'layout': layout, 'primaries': 'bt709', 'matrix': 'bt709',
            'full': False, 'turn': 0, 'at': 1000., 'age': 0, **meta}
    return json.dumps(meta).encode() + b'\n' + b''.join(p.tobytes() for p in planes)


class TestConversion:
    @pytest.mark.parametrize('form, pad', [('I420', 0), ('I420', 32), ('NV12', 0), ('NV12', 64)])
    @pytest.mark.parametrize('rgb', BARS)
    def test_colours(self, rgb, form, pad):
        image = frame_to_rgb(*split_frame(page_frame(BARS[rgb], 64, 36, form, pad)))
        assert image.shape == (36, 64, 3) and image.dtype == np.uint8
        assert np.abs(image.astype(int) - rgb).max() <= 2

    def test_odd_size(self):
        assert frame_to_rgb(*split_frame(page_frame(w=853, h=479))).shape == (479, 853, 3)

    def test_the_matrix_and_the_range_count(self):
        def colour(**meta):
            return frame_to_rgb(*split_frame(page_frame((100, 90, 200), 16, 16, **meta)))[0, 0].astype(int)

        limited = colour()
        assert np.abs(limited - colour(matrix='smpte170m')).max() > 10
        assert np.abs(limited - colour(full=True)).max() > 10

    @pytest.mark.parametrize('meta', [
        {'matrix': None}, {'matrix': 'bt2020-ncl'}, {'primaries': 'bt470bg'}, {'format': 'BGRX'}])
    def test_unknown_kinds_are_not_guessed(self, meta):
        with pytest.raises(RawFrameError):
            frame_to_rgb(*split_frame(page_frame(w=16, h=16, **meta)))

    @pytest.mark.parametrize('data', [b'', b'no header', b'{"bytes": \n12', page_frame(w=16, h=16)[:-1]])
    def test_broken_data(self, data):
        with pytest.raises(RawFrameError):
            split_frame(data)


    @pytest.mark.parametrize('layout', [
        [[0, 16], [256, 8], [312, 8]], [[0, 16], [256, 8], [-8, 8]], [[0, 8], [256, 8], [320, 8]], [[0, 16], [256, 8]]])
    def test_a_layout_past_the_end_reads_no_foreign_memory(self, layout):
        meta, pixels = split_frame(page_frame(w=16, h=16))
        with pytest.raises(RawFrameError):
            frame_to_rgb({**meta, 'layout': layout}, pixels[:368])


@pytest.fixture
def device(monkeypatch):
    dev = CloudWebDevice.__new__(CloudWebDevice)
    dev._browser = MagicMock(is_alive=lambda: True)
    dev._cdp = MagicMock(is_connected=True)
    dev._frame_notes, dev._frame_time, dev._raw_over = set(), 0., False
    dev._raw_refused = Timer(cloud_web.RAW_FRAME_REFUSED, count=cloud_web.RAW_FRAME_TRIES - 1)
    dev._frame_times = collections.deque(maxlen=4)
    dev._screenshot_mime, dev._screenshot_quality = 'image/png', 1.0
    import cv2
    png = base64.b64encode(cv2.imencode('.png', np.full((720, 1280, 3), 77, np.uint8))[1].tobytes()).decode()
    dev._eval = lambda expr, **_: {'w': 1280, 'h': 720, 'b64': png}
    dev.log = []
    monkeypatch.setattr(cloud_web.logger, 'info', lambda text: dev.log.append(('info', text)))
    monkeypatch.setattr(cloud_web.logger, 'warning', lambda text: dev.log.append(('warning', text)))
    monkeypatch.setattr(cloud_web.time, 'time', lambda: 5000.)
    return dev


class TestScreenshot:
    def test_from_the_decoder(self, device):
        device._cdp.evaluate_blob.return_value = page_frame(at=4999880., age=120)
        for _ in range(3):
            image = device.screenshot_method()
        assert image.shape == (720, 1280, 3) and image[0, 0, 0] > 250 and image[0, 0, 2] < 5
        assert device._frame_time == pytest.approx(4999.88)
        assert device.log == [('info', 'CloudWeb frames from the decoder: I420 1280x720 bt709 limited')]

    def test_a_clock_of_the_page_that_is_wrong_does_not_count(self, device):
        device._cdp.evaluate_blob.return_value = page_frame(at=1., age=50)
        device.screenshot_method()
        assert device._frame_time == pytest.approx(4999.95)

    def test_the_time_belongs_to_the_picture_not_to_the_last_capture(self, device, monkeypatch):
        # A fight by hand: the thread has captured two more when the look gets its picture
        first = [page_frame(at=4999000. + n * 100, age=1000. - n * 100) for n in range(3)]
        device._cdp.evaluate_blob.side_effect = first
        images = [CloudWebDevice.screenshot_method(device) for _ in range(3)]
        for name in ('stuck_record_check', '_on_new_screenshot', 'backend_send_preview'):
            monkeypatch.setattr(device, name, lambda: None, raising=False)
        monkeypatch.setattr(device, 'screenshot_deque_append', lambda image: None, raising=False)
        device._screenshot_interval = MagicMock()
        device._screen_size_checked = device._screen_black_checked = True
        for n in (0, 2):
            device.screenshot_method = lambda n=n: images[n]
            device.screenshot()
            assert device.frame_time == pytest.approx(4999. + n * .1)

    @pytest.mark.parametrize('w, h', [(1920, 1080), (854, 480)])
    def test_other_tiers(self, device, w, h):
        device._cdp.evaluate_blob.return_value = page_frame(w=w, h=h)
        assert device.screenshot_method().shape == (720, 1280, 3)

    @pytest.mark.parametrize('answer, level', [
        ('no new frame', 'warning'), ('no frame yet', 'info'), (None, 'warning'), (page_frame(matrix=None), 'warning'),
        (CDPError('IO.resolveBlob', -32000, 'gone'), 'warning'), (RuntimeError('JS exception'), 'warning')])
    def test_the_png_takes_over(self, device, answer, level):
        device._cdp.evaluate_blob.side_effect = [answer] * 2
        assert device.screenshot_method()[0, 0, 0] == 77
        device.screenshot_method()
        assert device._frame_time == 5000.
        assert [row[0] for row in device.log] == [level]

    def test_a_kind_that_is_never_converted_is_not_fetched_for_ever(self, device):
        device._cdp.evaluate_blob.return_value = page_frame(matrix=None)
        asked, png = [], device._eval
        device._eval = lambda expr, **kw: asked.append('endRaw' in expr) or png(expr, **kw)
        # A page that is being replaced answers with errors for some seconds
        for _ in range(10):
            assert device.screenshot_method()[0, 0, 0] == 77
        assert device._cdp.evaluate_blob.call_count == 10 and not any(asked)
        device._raw_refused.set(cloud_web.RAW_FRAME_REFUSED + 1, count=10)
        for _ in range(10):
            assert device.screenshot_method()[0, 0, 0] == 77
        assert device._cdp.evaluate_blob.call_count == 11 and sum(asked) == 1
        assert [row[0] for row in device.log] == ['warning'] * 2

    def test_what_passes_is_asked_again(self, device):
        good = page_frame()
        device._cdp.evaluate_blob.side_effect = [
            *['no new frame'] * 9, good, *[page_frame(matrix=None)] * 2, good, *[page_frame(matrix=None)] * 2, good]
        images = [device.screenshot_method() for _ in range(16)]
        assert [bool(i[0, 0, 0] == 77) for i in images] == [True] * 9 + [False, True, True, False, True, True, False]

    @pytest.mark.parametrize('error', [CDPClosedError('closed'), TimeoutError('slow')])
    def test_a_lost_browser_is_no_reason_for_a_png(self, device, error):
        device._cdp.evaluate_blob.side_effect = error
        with pytest.raises(GameNotRunningError):
            device.screenshot_method()


class TestBlob:
    @pytest.fixture
    def cdp(self):
        cdp = CDPClient.__new__(CDPClient)
        cdp.sent, cdp.posted, cdp.answers = [], [], []
        cdp.call = lambda method, params, timeout: cdp.sent.append(method) or cdp.answers.pop(0)
        cdp.post = lambda method, params: cdp.posted.append(method)
        return cdp

    def test_in_parts(self, cdp):
        cdp.answers = [
            {'result': {'type': 'object', 'className': 'Blob', 'objectId': '1'}}, {'uuid': 'u'},
            {'data': base64.b64encode(b'\x00\xff').decode(), 'base64Encoded': True, 'eof': False},
            {'data': base64.b64encode(b'\n').decode(), 'base64Encoded': True, 'eof': True}]
        assert cdp.evaluate_blob('x') == b'\x00\xff\n'
        assert cdp.sent == ['Runtime.evaluate', 'IO.resolveBlob', 'IO.read', 'IO.read']
        assert cdp.posted == ['IO.close', 'Runtime.releaseObject']

    def test_a_reason_instead(self, cdp):
        cdp.answers = [{'result': {'type': 'string', 'value': 'no track'}}]
        assert cdp.evaluate_blob('x') == 'no track'
        assert not cdp.posted

    def test_exception(self, cdp):
        cdp.answers = [{'result': {}, 'exceptionDetails': {'text': 'Uncaught'}}]
        with pytest.raises(RuntimeError):
            cdp.evaluate_blob('x')


class TestFrameTime:
    @pytest.mark.parametrize('taken, expected', [(4999.5, 4999.5), (None, 5000.)])
    def test_the_walk_goes_by_the_time_of_the_frame(self, monkeypatch, taken, expected):
        from types import SimpleNamespace

        from tasks.map.control import control
        monkeypatch.setattr(control.time, 'time', lambda: 5000.)
        walk = SimpleNamespace(device=SimpleNamespace(screenshot=lambda: None, frame_time=taken))
        assert control.MapControl.map_screenshot(walk) == expected


@pytest.mark.parametrize('seen,late', [(4999.9, False), (4998.5, False), (4997.6, True), (0., False)])
def test_a_click_on_an_old_picture_is_told(device, monkeypatch, seen, late):
    device._image_time = seen
    monkeypatch.setattr(CloudWebDevice, 'touch', property(lambda self: MagicMock()))
    monkeypatch.setattr(device, 'handle_control_check', lambda button: None, raising=False)
    monkeypatch.setattr(cloud_web, 'get_button', lambda button: button)
    button = MagicMock(button=(10, 10, 20, 20))
    device.click(button)
    assert any('seen 2.4s ago' in str(text) for _, text in device.log) == late
    # A series is not judged by the picture before it
    device.log.clear()
    device.click(button, control_check=False)
    assert not any('Late click' in str(text) for _, text in device.log)
