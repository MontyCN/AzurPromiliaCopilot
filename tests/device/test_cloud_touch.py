"""
The press on the throw button in the page itself: sent only if the video shows the button right then, and taken back by
the page once it shows the world HUD, where the attack button lies under it. The script of the page runs in node, with
a video that shows the frames of 12-23 12:47.
"""
import json
import shutil
import subprocess
from pathlib import Path

import cv2
import pytest
from alasio.base.image.color import rgb2luma

from assets.base.page.asset import MAIN_GOTO_MENU
from assets.kibo.catch.asset import STARLINK_CHECK
from module.base.button import get_button
from module.device.cloud_patch import APC_RUNTIME_JS
from module.device.cloud_web import CloudWebDevice

FRAMES = Path(__file__).parents[2] / 'collection' / 'kibo'
PAGE = r"""
const fs = require('fs');
const [dir, order, path, then] = process.argv.slice(2);
const W = 1280, H = 720;
const read = (name) => fs.readFileSync(`${dir}/${name}.luma`);
const shows = { b: read('before'), a: read('after') };
let shown = 0;
const log = [];
// A dash at the end: the stream stands still from there on
const frozen = order.endsWith('-');
const last = order.length - (frozen ? 2 : 1);
const now = () => shows[order[Math.min(shown, last)]];
const el = () => ({ style: {}, appendChild() {}, addEventListener() {}, click() {} });
const video = Object.assign(el(), {
  tagName: 'VIDEO', videoWidth: W, videoHeight: H, srcObject: {}, readyState: 4,
  getBoundingClientRect: () => ({ left: 0, top: 0, width: W, height: H }),
  dispatchEvent: (e) => log.push([e.type, Math.round(e.clientX), Math.round(e.clientY), shown]),
});
video.ownerDocument = { defaultView: { getComputedStyle: () => ({ objectFit: 'fill' }) } };
video.requestVideoFrameCallback = (cb) => setTimeout(() => {
  if (frozen && shown >= last) return;
  shown++;
  cb(performance.now(), { presentationTime: performance.now() });
}, 5);
const canvas = () => {
  let part;
  return Object.assign(el(), { getContext: () => ({
    drawImage(v, x, y, w, h) { part = [x, y, w, h]; },
    getImageData() {
      const [x, y, w, h] = part, out = new Uint8ClampedArray(w * h * 4);
      for (let j = 0; j < h; j++) for (let i = 0; i < w; i++) {
        const at = (j * w + i) * 4;
        out.fill(now()[(y + j) * W + x + i], at, at + 4);
      }
      return { data: out };
    },
  }) });
};
global.window = global;
global.location = { href: '', hostname: '' };
global.localStorage = { getItem: () => null, setItem() {} };
global.addEventListener = () => {};
global.document = {
  head: el(), body: el(), documentElement: el(), cookie: '', visibilityState: 'visible',
  getElementById: (id) => (id === 'WelinkGameVideo' ? video : null),
  querySelector: () => null, querySelectorAll: () => [], addEventListener() {},
  createElement: (tag) => (tag === 'canvas' ? canvas() : el()),
};
class Event { constructor(type, init) { Object.assign(this, init, { type }); } }
global.PointerEvent = global.MouseEvent = Event;
if (path === 'frame') {
  // Rows with padding behind them, as decoders give them
  global.VideoFrame = class {
    constructor() {
      this.format = 'I420';
      this.visibleRect = { x: 0, y: 0, width: W, height: H };
      this.picture = now();
    }
    allocationSize({ rect }) { return (rect.width + 16) * rect.height * 2; }
    async copyTo(to, { rect }) {
      if (rect.x % 2 || rect.y % 2 || rect.width % 2 || rect.height % 2) throw new Error('odd');
      const stride = rect.width + 16;
      for (let j = 0; j < rect.height; j++) {
        const at = (rect.y + j) * W + rect.x;
        to.set(this.picture.subarray(at, at + rect.width), 32 + j * stride);
      }
      return [{ offset: 32, stride }];
    }
    close() {}
  };
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
(async () => {
  eval(fs.readFileSync(`${dir}/runtime.js`, 'utf8'));
  const { on, off } = JSON.parse(fs.readFileSync(`${dir}/marks.json`, 'utf8'));
  const bridge = window.__apcBridge;
  const res = await bridge.guardedDown(3, 1057, 527, on, off);
  if (then === 'attack') {
    // Up, and the finger holds the attack button before the watch has had its next look
    bridge.dispatchBatch([['u', 3]]);
    bridge.dispatchBatch([['d', 3, 1050, 530]]);
  }
  await sleep(path === 'frame' ? 200 : 900);
  // What a sweep of the aim sends without knowing of the page's own release
  bridge.dispatchBatch([['m', 3, 1000, 500]]);
  bridge.dispatchBatch([['u', 3]]);
  // The next touch of that finger is an ordinary one
  bridge.dispatchBatch([['d', 3, 100, 100], ['m', 3, 120, 100], ['u', 3]]);
  console.log(JSON.stringify({ res, log: log.filter((e) => e[0].startsWith('pointer')) }));
  process.exit(0);
})();
"""


@pytest.fixture(scope='module')
def page(tmp_path_factory):
    if shutil.which('node') is None:
        pytest.skip('node is not installed')
    folder = tmp_path_factory.mktemp('page')
    for name in ('before', 'after'):
        image = cv2.cvtColor(cv2.imread(str(FRAMES / f'hit_{name}.webp')), cv2.COLOR_BGR2RGB)
        (folder / f'{name}.luma').write_bytes(rgb2luma(image).tobytes())
        if name == 'before':
            assert get_button(STARLINK_CHECK).match(image)
    marks = {'on': CloudWebDevice._touch_mark(get_button(STARLINK_CHECK)),
             'off': CloudWebDevice._touch_mark(get_button(MAIN_GOTO_MENU))}
    (folder / 'marks.json').write_text(json.dumps(marks))
    (folder / 'runtime.js').write_text(APC_RUNTIME_JS)
    (folder / 'page.js').write_text(PAGE)

    def run(order, path, then=''):
        out = subprocess.run(['node', str(folder / 'page.js'), str(folder), order, path, then],
                             capture_output=True, text=True, timeout=60)
        assert out.returncode == 0 and out.stdout, out.stderr
        return json.loads(out.stdout.splitlines()[-1])
    return run


# The decoded frame, and the canvas where the browser has no VideoFrame or the stream another size
@pytest.mark.parametrize('path', ['frame', 'canvas'])
class TestTouchInThePage:
    NEXT = [['pointerdown', 100, 100], ['pointermove', 120, 100], ['pointerup', 120, 100]]

    def test_down_while_the_button_shows(self, page, path):
        out = page('b', path)
        assert out['res']['down'] and out['res']['similarity'] > 0.9 and out['res']['gap'] is not None
        assert [e[:3] for e in out['log']] == [
            ['pointerdown', 1057, 527], ['pointermove', 1000, 500], ['pointerup', 1000, 500]] + self.NEXT

    def test_nothing_sent_on_the_world_hud(self, page, path):
        out = page('ba', path)
        assert not out['res']['down'] and out['res']['similarity'] < 0.5
        assert ['pointerdown', 1057, 527] not in [e[:3] for e in out['log']]

    def test_up_by_itself_once_she_is_hit(self, page, path):
        out = page('bbba', path)
        down, up = out['log'][:2]
        assert down[:3] == ['pointerdown', 1057, 527] and up[:3] == ['pointerup', 1057, 527]
        # On the second frame of the world HUD, no move of the sweep after it
        assert up[3] - 3 <= 3
        assert [e[:3] for e in out['log']][2:] == self.NEXT

    def test_nothing_sent_on_an_old_picture(self, page, path):
        out = page('b-', path)
        assert not out['res']['down'] and out['res']['fresh'] == 0
        assert 'pointerdown' not in [e[0] for e in out['log'] if e[1:3] == [1057, 527]]

    def test_the_next_touch_of_the_finger_is_not_lifted(self, page, path):
        out = page('bba', path, then='attack')
        assert [e[:3] for e in out['log']] == [
            ['pointerdown', 1057, 527], ['pointerup', 1057, 527], ['pointerdown', 1050, 530],
            ['pointermove', 1000, 500], ['pointerup', 1000, 500]] + self.NEXT
