"""
JS injection and runtime helpers for running official 《云·蓝色星原》 Web Cloud Game
in native Android touch UI mode at exact 1280x720 with zero safe-area inset.
"""
import re

CLOUDGAME_URL = 'https://azurpromilia.manjuu.com/cloudgame'
BILIBILI_CLOUDGAME_URL = 'bilibili://game_center/cloud_game_v2'
CLOUD_PROVIDERS = ('official', 'bilibili', 'custom')
LEGACY_PROVIDER_ALIASES: dict[str, str] = {}
CLOUDGAME_INDEX_JS_PATTERN = '*cloudgame/assets/index-*.js*'

# Matches Android Cloud App's ToolUtils.getBootStrapData() flags, but with zero horizontal inset
# so every edge HUD button aligns (dx=0, dy=0) with APC's 1280x720 Android templates.
DEFAULT_CMDLINE_SUFFIX = ' -clientPlatform=android -inputMode=touch -safeArea=0.000,0.000,1.000,1.000'


def resolve_cloudgame_url(provider: str = 'official', custom_url: str = '') -> tuple[str, str]:
    """
    Resolve `(provider_key, target_url)` from `CloudGame.Provider` and `CloudGame.CustomUrl`.
    Validates `http(s)://` URL schemes so arbitrary `javascript:` / `file:` URIs are rejected.
    """
    prov = str(provider or 'official').strip().lower()
    prov = LEGACY_PROVIDER_ALIASES.get(prov, prov)
    if prov not in CLOUD_PROVIDERS:
        prov = 'official'
    raw_custom = str(custom_url or '').strip()
    if raw_custom and not (raw_custom.startswith('https://') or raw_custom.startswith('http://')):
        raise ValueError(f'Invalid CustomUrl {raw_custom!r}: must start with https:// or http://')
    if prov == 'official':
        return 'official', CLOUDGAME_URL
    if prov == 'bilibili':
        return 'bilibili', BILIBILI_CLOUDGAME_URL
    if not raw_custom:
        raise ValueError('请在「APC 设置 → 云游戏设置 → 自定义云游戏网址」中填写以 https:// 开头的网页云游戏地址')
    return 'custom', raw_custom


def mask_uid(uid: str) -> str:
    """Mask user/cloud UID before logging or storing summary metadata."""
    s = str(uid or '').strip()
    if not s:
        return ''
    if len(s) <= 6:
        return s[:2] + '***'
    return s[:4] + '***' + s[-3:]


def patch_cloudgame_js(text: str, cmdline_suffix: str = DEFAULT_CMDLINE_SUFFIX) -> tuple[str, dict[str, bool]]:
    """
    Patch Manjuu's cloudgame `index-*.js` bundle before its MD5 request signer runs:

    1. Append Android touch + zero safeArea flags to the `--mj-cloud-bootstrap-v1` cmdLine.
    2. Switch Welink Web SDK init from PC pointer-lock (`lockPoint:!0`) to mobile touch (`envType:'mobile'`).
    3. Expose `window.__apcWlcg` (WelinkCloudGame instance) and `window.__apcCleanExit` (graceful
       `playing/exit` + SDK exit), plus Zustand store hooks (`__apcPlayStore`, `__apcTermStore`,
       `__apcAssetStore`, `__apcSessionStore`) via unminified structural anchors.

    Returns:
        tuple[str, dict[str, bool]]: Patched JS text and patch result flags.
    """
    status = {
        'cmdline': False,
        'mobile': False,
        'wlcg': False,
        'clean_exit': False,
        'play_store': False,
        'term_store': False,
        'asset_store': False,
        'session_store': False,
    }

    # 1. Bootstrap cmdLine injection (resilient to minified symbol renames)
    cmd_re = re.compile(
        r'(--mj-cloud-bootstrap-v1\s*[\'"`][\s\S]{0,1600}?return\s+[\w$]+\+[\w$]+\.encode\(JSON\.stringify\([\w$]+\),!0\)\.trim\(\))'
    )
    m = cmd_re.search(text)
    if m:
        text = text[:m.end(1)] + f'+"{cmdline_suffix}"' + text[m.end(1):]
        status['cmdline'] = True

    # 2. Welink Web SDK mobile touch input mode
    mobile_anchor = 'lockPoint:!0,mouseShortcut:null'
    if mobile_anchor in text:
        text = text.replace(mobile_anchor, 'lockPoint:!1,envType:`mobile`,mouseShortcut:null', 1)
        status['mobile'] = True

    # 3. WelinkCloudGame instance hook — force standard WEBRTC (rtcType=1) + H.264 (codecType=18)
    #    and disable WebGL2 OffscreenCanvas enhance so Windows Chrome never stalls in WL_RTC/H.265.
    wlcg_re = re.compile(r'let\s+([\w$]+)=new\s+window\.WelinkCloudGame\(')
    m = wlcg_re.search(text)
    if m:
        var = m.group(1)
        # Match the closing paren of `new window.WelinkCloudGame(<arg>)`
        paren_start = m.end() - 1
        depth = 0
        end_idx = -1
        for i in range(paren_start, min(len(text), paren_start + 256)):
            ch = text[i]
            if ch == '(':
                depth += 1
            elif ch == ')':
                depth -= 1
                if depth == 0:
                    end_idx = i + 1
                    break
        if end_idx > paren_start:
            ctor_call = text[m.start() + len(f'let {var}='):end_idx]
            wrapped = (
                f'let {var}=window.__apcWlcg='
                f'(window.__apcBridge&&window.__apcBridge.prepareWlcg'
                f'?window.__apcBridge.prepareWlcg({ctor_call}):{ctor_call})'
            )
            text = text[:m.start()] + wrapped + text[end_idx:]
        else:
            text = text[:m.start()] + f'let {var}=window.__apcWlcg=new window.WelinkCloudGame(' + text[m.end():]
        status['wlcg'] = True

    # 4. Graceful session exit hook (`playing/exit` + SDK exitGame)
    exit_re = re.compile(
        r'(async\s+function\s+([\w$]+)\(\)\{await\s+[\w$]+\(\),[\w$]+\(\)\})'
    )
    # Narrow around `exitGame()}catch{}` so we hook the exact session exit function
    exit_pos = text.find('exitGame()}catch{}')
    if exit_pos >= 0:
        m = exit_re.search(text, exit_pos, exit_pos + 320)
        if m:
            fn = m.group(2)
            text = text[:m.end(1)] + f'window.__apcCleanExit={fn};' + text[m.end(1):]
            status['clean_exit'] = True

    # 5. Play state store (`remoteImeOpen`, `connectionState`, `fatalError`, `videoReady`, `isReconnecting`)
    play_re = re.compile(r'(remoteImeOpen:!1[\s\S]{0,600}?,)([\w$]+)(=[\w$]+\(\()')
    m = play_re.search(text)
    if m:
        var = m.group(2)
        text = text[:m.start(2)] + f'{var}=window.__apcPlayStore' + text[m.end(2):]
        status['play_store'] = True

    # 6. Session termination store (`sessionTerminated`, `sessionTerminateCode`, `sessionTerminateMsg`)
    term_re = re.compile(r'(sessionTerminated:!1[\s\S]{0,200}?,)([\w$]+)(=[\w$]+\()')
    m = term_re.search(text)
    if m:
        var = m.group(2)
        text = text[:m.start(2)] + f'{var}=window.__apcTermStore' + text[m.end(2):]
        status['term_store'] = True

    # 7. User asset store (`unlimitedCard`, `time`, `assets`, `profile`)
    asset_re = re.compile(r'(unlimitedCard:null[\s\S]{0,200}?,)([\w$]+)(=[\w$]+\()')
    m = asset_re.search(text)
    if m:
        var = m.group(2)
        text = text[:m.start(2)] + f'{var}=window.__apcAssetStore' + text[m.end(2):]
        status['asset_store'] = True

    # 8. Queue / session dispatch store (`status`, `sessionId`, `isPlaying`, `isReady`, `queueMinutes`)
    sess_re = re.compile(
        r'(?:,|;|\bvar\s+|\blet\s+|\bconst\s+)([\w$]+)'
        r'(=[\w$]+\([^;{}]{0,40}\{[^;]{0,120}setStatus:[^;]{0,350}setDispatchParams:)'
    )
    m = sess_re.search(text)
    if m:
        var = m.group(1)
        text = text[:m.start(1)] + f'{var}=window.__apcSessionStore' + text[m.end(1):]
        status['session_store'] = True

    return text, status


# Injected into the cloudgame page to drive multi-touch PointerEvents, fast video frame grab,
# virtual IME / keyboard input, and clean hiding of web overlays that would intercept edge clicks.
APC_RUNTIME_JS = r"""
(() => {
  if (window.__apcBridge) return 'exists';

  const activeContacts = new Map();
  let primaryContact = null;
  let canvas = null;
  let ctx = null;

  function iterCandidateDocs() {
    const docs = [document];
    for (const frame of Array.from(document.querySelectorAll('iframe'))) {
      try {
        if (frame.contentDocument) docs.push(frame.contentDocument);
      } catch {}
    }
    return docs;
  }

  function findVideoEl() {
    const direct = (
      document.getElementById('WelinkGameVideo') ||
      document.querySelector('#gameVideo video, #gameVideo canvas')
    );
    if (direct) return direct;
    let best = null;
    let bestArea = 0;
    for (const doc of iterCandidateDocs()) {
      for (const el of Array.from(doc.querySelectorAll('video, canvas'))) {
        const tag = (el.tagName || '').toUpperCase();
        const rect = el.getBoundingClientRect();
        if (rect.width < 160 || rect.height < 90) continue;
        const style = (doc.defaultView || window).getComputedStyle(el);
        if (style.display === 'none' || style.visibility === 'hidden') continue;
        if (tag === 'VIDEO') {
          const vw = Number(el.videoWidth || 0);
          const vh = Number(el.videoHeight || 0);
          if (!el.srcObject && !el.currentSrc && vw < 160) continue;
          const score = Math.max(vw * vh, rect.width * rect.height) + (el.srcObject ? 1e8 : 0);
          if (score > bestArea) {
            bestArea = score;
            best = el;
          }
        } else if (tag === 'CANVAS') {
          const cw = Number(el.width || 0);
          const ch = Number(el.height || 0);
          if (cw < 640 || ch < 360) continue;
          const score = cw * ch;
          if (score > bestArea) {
            bestArea = score;
            best = el;
          }
        }
      }
    }
    return best;
  }

  function touchTarget() {
    return (
      document.getElementById('gamePlayLayer') ||
      document.querySelector('[class*="cloud-player"], [class*="game-player"], [id*="cloudPlayer"]') ||
      findVideoEl()
    );
  }

  function installSingleTabHook() {
    if (window.__apcSingleTabInstalled) return;
    window.__apcSingleTabInstalled = true;
    if (!/(bilibili\.com|biligame\.com)/i.test(location.hostname || '')) return;
    const origOpen = window.open;
    window.open = function (url, target, features) {
      if (url && typeof url === 'string' && /^https?:/i.test(url)) {
        location.href = url;
        return window;
      }
      return origOpen ? origOpen.call(window, url, target, features) : null;
    };
    document.addEventListener('click', (e) => {
      const a = e.target && e.target.closest ? e.target.closest('a[target="_blank"]') : null;
      if (a && a.href && /^https?:/i.test(a.href)) {
        a.removeAttribute('target');
      }
    }, true);
  }

  function prepareWlcg(inst) {
    try {
      // Force standard WebRTC (rtcType=1) + H.264 (codecType=18) so Windows Chrome/Edge never
      // picks WL_RTC (WebTransport + WebCodecs H.265 + MediaStreamTrackGenerator) or WebRTC H.265,
      // which frequently stalls at 0x0 or 2x2 black frames under --headless=new.
      if (window.WelinkCloudGame) {
        window.WelinkCloudGame.rtcDetect = async () => ({ codec: 18, rtcType: 1 });
      }
      if (inst) {
        if (typeof inst.setRtcType === 'function') inst.setRtcType(1);
        inst._manualRtcType = true;
        if (inst.configs) inst.configs.rtcType = 1;
        inst.getMediaCodecType = async () => 18;
        inst.isOpenEnhance = false;
        inst.supportEnhance = false;
        inst.openEnhance = () => false;
        inst.openSuperResolution = () => false;
        if (typeof inst.startGame === 'function' && !inst.__apcStartWrapped) {
          const origStart = inst.startGame.bind(inst);
          inst.__apcStartWrapped = true;
          inst.startGame = function (sdkData, mode) {
            try {
              if (typeof inst.setRtcType === 'function') inst.setRtcType(1);
              if (inst.configs) inst.configs.rtcType = 1;
              inst.isOpenEnhance = false;
              inst.supportEnhance = false;
              if (sdkData && typeof sdkData === 'string') {
                const parsed = JSON.parse(sdkData);
                if (parsed) {
                  if (String(parsed.codecType) === '21') parsed.codecType = '18';
                  if (parsed.qualityEnhancement) parsed.qualityEnhancement = 0;
                  sdkData = JSON.stringify(parsed);
                }
              } else if (sdkData && typeof sdkData === 'object') {
                const next = Object.assign({}, sdkData, { qualityEnhancement: 0 });
                if (String(next.codecType) === '21') next.codecType = '18';
                sdkData = next;
              }
            } catch {}
            return origStart(sdkData, mode);
          };
        }
      }
    } catch {}
    return inst;
  }

  function recoverStream() {
    const v = findVideoEl();
    if (v && v.tagName === 'VIDEO') {
      try {
        v.muted = true;
        if (v.srcObject) v.play().catch(() => {});
      } catch {}
    }
    const w = window.__apcWlcg;
    if (!w) return 'no_wlcg';
    try {
      const rtcType = w.configs ? w.configs.rtcType : null;
      const codec = w.sdkData ? String(w.sdkData.codecType || '') : '';
      if ((rtcType !== 1 || codec === '21') && typeof w.downgradeWebRtc === 'function') {
        w.downgradeWebRtc();
      }
      if (typeof w.reconnectServer === 'function') {
        w.reconnectServer();
        return 'reconnected';
      }
    } catch (e) {
      return 'error:' + String(e);
    }
    return 'noop';
  }

  function ensureStyle() {
    if (document.getElementById('apc-cloud-overlay-hide')) return;
    const style = document.createElement('style');
    style.id = 'apc-cloud-overlay-hide';
    // Hide the cloud floating toolbar / latency badge when streaming so edge taps hit the game directly.
    style.textContent = `
      [class*="floating"], [class*="Floating"], [class*="toolbar"], [class*="Toolbar"],
      [class*="network-overlay"], [class*="NetworkOverlay"], [class*="latency"] {
        pointer-events: none !important;
      }
    `;
    document.head && document.head.appendChild(style);
  }

  function videoContentBox(video) {
    const rect = video.getBoundingClientRect();
    if (!rect.width || !rect.height) return null;
    try {
      const fit = ((video.ownerDocument.defaultView || window).getComputedStyle(video).objectFit || '').toLowerCase();
      const vw = Number(video.videoWidth || video.width || 1280);
      const vh = Number(video.videoHeight || video.height || 720);
      if (fit === 'contain' && vw > 0 && vh > 0) {
        const streamRatio = vw / vh;
        const boxRatio = rect.width / rect.height;
        if (Math.abs(streamRatio - boxRatio) > 0.02) {
          if (boxRatio > streamRatio) {
            const w = rect.height * streamRatio;
            return { left: rect.left + (rect.width - w) / 2, top: rect.top, width: w, height: rect.height };
          }
          const h = rect.width / streamRatio;
          return { left: rect.left, top: rect.top + (rect.height - h) / 2, width: rect.width, height: h };
        }
      }
    } catch {}
    return { left: rect.left, top: rect.top, width: rect.width, height: rect.height };
  }

  function dispatchPointer(type, contact, x, y) {
    const target = touchTarget();
    const video = findVideoEl() || target;
    if (!target || !video) return false;
    const box = videoContentBox(video);
    if (!box || !box.width || !box.height) return false;
    // APC always speaks in 1280x720 logical coordinates regardless of video stream resolution (720p/1080p)
    const logicalW = 1280;
    const logicalH = 720;
    const clampedX = Math.max(0, Math.min(logicalW - 1, Number(x) || 0));
    const clampedY = Math.max(0, Math.min(logicalH - 1, Number(y) || 0));
    const cx = box.left + clampedX * (box.width / logicalW);
    const cy = box.top + clampedY * (box.height / logicalH);
    const pointerId = (contact | 0) + 1;
    const buttons = type === 'pointerup' || type === 'pointercancel' ? 0 : 1;
    if (type === 'pointerdown' && activeContacts.size === 0) {
      primaryContact = contact;
    }
    const isPrimary = primaryContact !== null ? contact === primaryContact : contact === 0;
    const evt = new PointerEvent(type, {
      bubbles: true,
      cancelable: true,
      composed: true,
      pointerId,
      pointerType: 'touch',
      isPrimary,
      clientX: cx,
      clientY: cy,
      screenX: cx,
      screenY: cy,
      width: 1,
      height: 1,
      pressure: buttons ? 0.5 : 0,
      button: type === 'pointermove' ? -1 : 0,
      buttons,
    });
    target.dispatchEvent(evt);
    // Fallback synthetic MouseEvent for non-Welink (Bilibili / generic WebRTC) cloud players on primary finger
    if (!window.__apcWlcg && isPrimary) {
      const mType = type === 'pointerdown' ? 'mousedown' : (type === 'pointermove' ? 'mousemove' : 'mouseup');
      target.dispatchEvent(new MouseEvent(mType, {
        bubbles: true,
        cancelable: true,
        clientX: cx,
        clientY: cy,
        screenX: cx,
        screenY: cy,
        button: 0,
        buttons,
      }));
      if (type === 'pointerup') {
        target.dispatchEvent(new MouseEvent('click', {
          bubbles: true,
          cancelable: true,
          clientX: cx,
          clientY: cy,
          screenX: cx,
          screenY: cy,
          button: 0,
        }));
      }
    }
    if (type === 'pointerdown' || type === 'pointermove') {
      activeContacts.set(contact, [clampedX, clampedY]);
    } else {
      activeContacts.delete(contact);
      if (contact === primaryContact) {
        primaryContact = activeContacts.size > 0 ? activeContacts.keys().next().value : null;
      }
    }
    return true;
  }

  function dispatchBatch(ops) {
    let ok = true;
    for (const op of ops) {
      const kind = op[0];
      const contact = op[1];
      if (kind === 'd') lifted.delete(contact);
      // The watch was for the touch of guardedDown() only, this finger is something else from now on
      if (kind !== 'm' && watched && watched.contact === contact) watched = null;
      // The watch took this finger up: its moves would drag nothing
      if (kind === 'm' && lifted.has(contact)) continue;
      if (kind === 'd') {
        ok = dispatchPointer('pointerdown', contact, op[2], op[3]) && ok;
      } else if (kind === 'm') {
        ok = dispatchPointer('pointermove', contact, op[2], op[3]) && ok;
      } else if (kind === 'u') {
        if (!activeContacts.has(contact)) continue;
        const prev = activeContacts.get(contact);
        ok = dispatchPointer('pointerup', contact, prev[0], prev[1]) && ok;
      }
    }
    return ok;
  }

  function releaseAll() {
    for (const [contact, pos] of Array.from(activeContacts.entries())) {
      dispatchPointer('pointerup', contact, pos[0], pos[1]);
    }
    activeContacts.clear();
    primaryContact = null;
    lifted.clear();
    watched = null;
  }

  // A touch that depends on what the video shows at that moment, see CloudWebDevice.touch_down_on(). A mark is
  // {similarity, margin, templates: [{x, y, w, h, luma}]}, luma in base64, x and y of 1280x720
  let watched = null;
  const lifted = new Set();
  let patchCanvas = null;

  // Waits for the next frame of the video. `fresh` false if none came within `ms`: the stream stands still. A player
  // that does not tell of its frames (a canvas) is taken as it is after 50 ms, `shown` is null then
  function nextFrame(video, ms) {
    return new Promise((resolve) => {
      const told = typeof video.requestVideoFrameCallback === 'function';
      const timer = setTimeout(() => resolve({ shown: null, fresh: !told }), told ? ms : 50);
      if (!told) return;
      video.requestVideoFrameCallback((now, meta) => {
        clearTimeout(timer);
        resolve({ shown: (meta && meta.presentationTime) || now, fresh: true });
      });
    });
  }

  // Brightness of a part of the video. The plane of the decoded frame itself: a small drawImage() with getImageData()
  // blocks the page for ~105 ms on a host without a GPU, this takes 2-90 ms and blocks nothing
  async function videoLuma(video, x, y, w, h) {
    if (typeof VideoFrame === 'function' && video.videoWidth === 1280 && video.videoHeight === 720) {
      let frame = null;
      try {
        frame = new VideoFrame(video);
        if (/^(I420|NV12)/.test(frame.format || '')) {
          // Whole blocks of the colour planes
          const left = x & ~1;
          const top = y & ~1;
          const rect = {
            x: frame.visibleRect.x + left,
            y: frame.visibleRect.y + top,
            width: (x + w - left + 1) & ~1,
            height: (y + h - top + 1) & ~1,
          };
          const data = new Uint8Array(frame.allocationSize({ rect }));
          const { offset, stride } = (await frame.copyTo(data, { rect }))[0];
          return { data, stride, start: offset + (y - top) * stride + (x - left), blocks: false };
        }
      } catch {
      } finally {
        if (frame) frame.close();
      }
    }
    try {
      if (!patchCanvas) patchCanvas = document.createElement('canvas');
      patchCanvas.width = w;
      patchCanvas.height = h;
      const pen = patchCanvas.getContext('2d', { willReadFrequently: true });
      const k = (video.videoWidth || video.width || 1280) / 1280;
      pen.drawImage(video, x * k, y * k, w * k, h * k, 0, 0, w, h);
      const rgba = pen.getImageData(0, 0, w, h).data;
      const data = new Uint8Array(w * h);
      for (let i = 0; i < data.length; i++) {
        data[i] = (rgba[i * 4] * 299 + rgba[i * 4 + 1] * 587 + rgba[i * 4 + 2] * 114) / 1000;
      }
      return { data, stride: w, start: 0, blocks: true };
    } catch {
      return null;
    }
  }

  function prepareMark(mark) {
    for (const t of mark.templates) {
      const raw = atob(t.luma);
      let sum = 0;
      for (let i = 0; i < raw.length; i++) sum += raw.charCodeAt(i);
      t.values = Float64Array.from(raw, (c) => c.charCodeAt(0) - sum / raw.length);
      t.norm = Math.sqrt(t.values.reduce((all, v) => all + v * v, 0));
    }
    return mark;
  }

  // Best normed correlation of a template around its place, cv2.TM_CCOEFF_NORMED
  function bestMatch(luma, t, margin) {
    const n = t.w * t.h;
    const row = luma.stride;
    let best = -1;
    for (let dy = 0; dy <= 2 * margin; dy++) {
      for (let dx = 0; dx <= 2 * margin; dx++) {
        let sum = 0;
        let square = 0;
        let cross = 0;
        for (let j = 0, i = 0; j < t.h; j++) {
          let p = luma.start + (dy + j) * row + dx;
          for (let end = i + t.w; i < end; i++, p++) {
            const v = luma.data[p];
            sum += v;
            square += v * v;
            cross += v * t.values[i];
          }
        }
        const norm = Math.sqrt(Math.max(square - (sum * sum) / n, 0)) * t.norm;
        if (norm > 0) best = Math.max(best, cross / norm);
      }
    }
    return best;
  }

  async function markSeen(video, mark) {
    const m = mark.margin;
    let similarity = -1;
    let blocks = false;
    for (const t of mark.templates) {
      const luma = await videoLuma(video, t.x - m, t.y - m, t.w + 2 * m, t.h + 2 * m);
      if (!luma) continue;
      blocks = luma.blocks;
      similarity = Math.max(similarity, bestMatch(luma, t, m));
    }
    return { seen: similarity >= mark.similarity, similarity, blocks };
  }

  // The finger goes up by itself on the second new frame in a row that shows the mark
  async function watchDown(contact, video, off) {
    const mine = { contact };
    watched = mine;
    let hits = 0;
    while (watched === mine && activeContacts.has(contact)) {
      const { fresh } = await nextFrame(video, 300);
      if (!fresh) continue;
      const { seen, blocks } = await markSeen(video, off);
      if (watched !== mine || !activeContacts.has(contact)) return;
      hits = seen ? hits + 1 : 0;
      if (hits >= 2) {
        const pos = activeContacts.get(contact);
        dispatchPointer('pointerup', contact, pos[0], pos[1]);
        lifted.add(contact);
        return;
      }
      if (blocks) await new Promise((r) => setTimeout(r, 200));
    }
  }

  // Down once a new frame shows `on`. Nothing is sent on a picture that is not new
  async function guardedDown(contact, x, y, on, off) {
    const video = findVideoEl();
    if (!video) return { down: false, similarity: -1, gap: null, fresh: 0 };
    prepareMark(on);
    if (off) prepareMark(off);
    let last = -1;
    let frames = 0;
    for (let look = 0; look < 3; look++) {
      const { shown, fresh } = await nextFrame(video, 500);
      if (!fresh) continue;
      frames++;
      const { seen, similarity } = await markSeen(video, on);
      last = similarity;
      if (!seen) continue;
      lifted.delete(contact);
      const down = dispatchPointer('pointerdown', contact, x, y);
      const gap = shown === null ? null : performance.now() - shown;
      if (down && off) watchDown(contact, video, off);
      return { down, similarity, gap, fresh: frames };
    }
    return { down: false, similarity: last, gap: null, fresh: frames };
  }

  const MIN_VIDEO_W = 320;
  const MIN_VIDEO_H = 180;

  function videoMetrics(v) {
    if (!v) return { tag: null, w: 0, h: 0, readyState: 0, ready: false, paused: false, hasSrc: false };
    const tag = (v.tagName || '').toUpperCase();
    if (tag === 'CANVAS') {
      const w = Number(v.width || 0);
      const h = Number(v.height || 0);
      return { tag, w, h, readyState: 4, ready: w >= MIN_VIDEO_W && h >= MIN_VIDEO_H, paused: false, hasSrc: true };
    }
    const w = Number(v.videoWidth || 0);
    const h = Number(v.videoHeight || 0);
    const rs = Number(v.readyState || 0);
    return {
      tag,
      w,
      h,
      readyState: rs,
      ready: w >= MIN_VIDEO_W && h >= MIN_VIDEO_H && rs >= 2,
      paused: !!v.paused,
      hasSrc: !!v.srcObject,
    };
  }

  function grabFrame(mime = 'image/webp', quality = 0.98) {
    const v = findVideoEl();
    const m = videoMetrics(v);
    if (!m.ready) return null;
    if (!canvas || canvas.width !== m.w || canvas.height !== m.h) {
      canvas = document.createElement('canvas');
      canvas.width = m.w;
      canvas.height = m.h;
      ctx = canvas.getContext('2d');
    }
    try {
      ctx.drawImage(v, 0, 0, canvas.width, canvas.height);
    } catch {
      return null;
    }
    const dataUrl = mime === 'image/png' ? canvas.toDataURL('image/png') : canvas.toDataURL(mime, quality);
    const idx = dataUrl.indexOf(',');
    return {
      w: m.w,
      h: m.h,
      b64: idx >= 0 ? dataUrl.slice(idx + 1) : dataUrl,
    };
  }

  // The decoded frames of the stream, read from memory: nothing is drawn, packed or read back from the GPU.
  // Only the last one is kept, as a copy. A frame itself is closed at once, the decoder has few of them
  let tap = null;
  let tapEnd = '';
  const FIRST_FRAME_WAIT = 300;

  function closeTap(why) {
    const t = tap;
    tap = null;
    tapEnd = why;
    // Ends the reading only: the track belongs to the page and goes on
    if (t) t.reader.cancel().catch(() => {});
  }

  async function copyFrame(t, f) {
    const at = Date.now();
    // I420 lies in memory, a copy is nothing. Other frames come from a graphics card and are fetched back less often
    if (f.format !== 'I420' && t.held && at - t.held.at < 50) return;
    const { width: w, height: h } = f.visibleRect;
    const bytes = f.allocationSize();
    const buf = t.spare && t.spare.byteLength === bytes ? t.spare : new Uint8Array(bytes);
    t.spare = null;
    const layout = (await f.copyTo(buf)).map((p) => [p.offset, p.stride]);
    const { primaries, matrix, fullRange } = f.colorSpace;
    t.spare = t.held && t.held.buf;
    const meta = { format: f.format, w, h, bytes, layout, primaries, matrix, full: !!fullRange, turn: f.rotation || 0 };
    t.held = { at, buf, meta };
  }

  async function readTap(t) {
    let why = 'the track ended';
    try {
      for (;;) {
        const { value: f, done } = await t.reader.read();
        if (done) break;
        try {
          if (t !== tap) return;
          await copyFrame(t, f);
        } finally {
          f.close();
        }
      }
    } catch (e) {
      why = String(e);
    }
    if (t === tap) closeTap(why);
  }

  // The newest decoded frame as a Blob (a line of JSON, then the pixels), or the reason why there is none
  async function grabRaw(maxAge = 1000) {
    if (typeof MediaStreamTrackProcessor !== 'function') return 'no MediaStreamTrackProcessor';
    const v = findVideoEl();
    if (!videoMetrics(v).ready) return 'no video';
    const track = v.srcObject && v.srcObject.getVideoTracks ? v.srcObject.getVideoTracks()[0] : null;
    if (!track) return 'no track';
    if (tap && tap.track !== track) closeTap('another track');
    if (track.readyState !== 'live' || track.muted) {
      closeTap('');
      return track.muted ? 'the track is muted' : 'the track ended';
    }
    if (!tap) {
      tapEnd = '';
      try {
        const reader = new MediaStreamTrackProcessor({ track, maxBufferSize: 1 }).readable.getReader();
        tap = { track, reader, held: null, spare: null, until: performance.now() + FIRST_FRAME_WAIT };
      } catch (e) {
        return String(e);
      }
      readTap(tap);
    }
    const t = tap;
    // Waited for once, a track that gives nothing costs no time after that
    while (t === tap && !t.held && performance.now() < t.until) await new Promise((r) => setTimeout(r, 10));
    if (t !== tap) return tapEnd || 'another track';
    if (!t.held) return 'no frame yet';
    const { at, buf, meta } = t.held;
    const age = Date.now() - at;
    if (age > maxAge) return 'no new frame';
    if (meta.w !== v.videoWidth || meta.h !== v.videoHeight || meta.turn) return 'the size changes';
    return new Blob([JSON.stringify({ ...meta, at, age }), '\n', buf]);
  }

  function sendKey(code, down) {
    const w = window.__apcWlcg;
    if (!w || typeof w.onKeyBoardEvent !== 'function') return false;
    w.onKeyBoardEvent(code, down ? w.KEY_DOWN : w.KEY_UP);
    return true;
  }

  function tapKey(code) {
    if (!sendKey(code, true)) return false;
    sendKey(code, false);
    return true;
  }

  function imeOpen() {
    try {
      const ps = window.__apcPlayStore && window.__apcPlayStore.getState();
      if (ps && ps.remoteImeOpen) return true;
    } catch {}
    const el = document.querySelector('#wl_virtual_input');
    if (el && document.activeElement === el) return true;
    return false;
  }

  function closeImeLocal() {
    try {
      const ae = document.activeElement;
      if (ae && ae.tagName === 'INPUT') ae.blur();
    } catch {}
    try {
      window.__apcPlayStore?.getState?.()?.setRemoteImeOpen?.(false, true);
    } catch {}
  }

  async function inputText(text, clear = true) {
    const w = window.__apcWlcg;
    if (!w) return false;
    const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
    if (clear) {
      // Ctrl+A then Backspace clears a focused Windows/Unity text field. The keys need gaps: sent back to back right
      // after the tap on the field, Ctrl was missed and an "a" stayed in front of the text (12-22, every gift code
      // refused). The Backspaces after it remove whatever is left
      await sleep(250);
      sendKey(162, true);
      await sleep(40);
      tapKey(65);
      await sleep(40);
      sendKey(162, false);
      await sleep(40);
      for (let i = 0; i < 40; i++) {
        tapKey(8);
        await sleep(8);
      }
      await sleep(80);
    }
    if (text && typeof w.sendMSGToGame === 'function') {
      w.sendMSGToGame(String(text));
      await sleep(150);
    }
    tapKey(13);
    await sleep(60);
    closeImeLocal();
    return true;
  }

  function keyBack() {
    // 27 = KEYCODE_ESCAPE / KEYCODE_BACK in Welink Web SDK
    const ok = tapKey(27);
    closeImeLocal();
    return ok;
  }

  function status() {
    const v = findVideoEl();
    if (v && v.tagName === 'VIDEO' && v.paused && v.srcObject) {
      try {
        v.muted = true;
        v.play().catch(() => {});
      } catch {}
    }
    const m = videoMetrics(v);
    const w = window.__apcWlcg || null;
    const ps = window.__apcPlayStore?.getState?.() || null;
    const ts = window.__apcTermStore?.getState?.() || null;
    const as = window.__apcAssetStore?.getState?.() || null;
    const ss = window.__apcSessionStore?.getState?.() || null;
    const mjUid = localStorage.getItem('mj_uid') || '';
    const mjToken = !!localStorage.getItem('mj_utoken');
    const cookieStr = document.cookie || '';
    const biliMatch = cookieStr.match(/(?:^|;\s*)DedeUserID=(\d+)/);
    const biliUid = biliMatch ? biliMatch[1] : '';
    const isBiliDomain = /(bilibili\.com|biligame\.com)/i.test(location.hostname || '');
    const uid = mjUid || (biliUid ? `bili_${biliUid}` : '');
    const hasToken = isBiliDomain ? !!biliUid : (mjToken || !!biliUid);
    return {
      url: location.href,
      uid,
      hasToken,
      biliUid,
      hasBiliAuth: !!biliUid,
      hasVideo: m.ready,
      videoTag: m.tag,
      videoWidth: m.w,
      videoHeight: m.h,
      readyState: m.readyState,
      videoPaused: m.paused,
      hasSrcObject: m.hasSrc,
      visibilityState: document.visibilityState || '',
      rtcType: w && w.configs ? w.configs.rtcType : null,
      codecType: w && w.sdkData ? String(w.sdkData.codecType || '') : null,
      connectionState: ps ? ps.connectionState : null,
      gameState: ps ? ps.gameState : null,
      videoReady: ps ? !!ps.videoReady : false,
      audioReady: ps ? !!ps.audioReady : false,
      streamStats: ps ? ps.streamStats : null,
      remoteImeOpen: ps ? !!ps.remoteImeOpen : false,
      fatalError: ps ? ps.fatalError : null,
      connectionFailMessage: ps ? ps.connectionFailMessage : null,
      isReconnecting: ps ? !!ps.isReconnecting : false,
      isExiting: ps ? !!ps.isExiting : false,
      sessionTerminated: ts ? !!ts.sessionTerminated : false,
      sessionTerminateCode: ts ? ts.sessionTerminateCode : null,
      sessionTerminateMsg: ts ? ts.sessionTerminateMsg : '',
      queueStatus: ss ? ss.status : null,
      queueMinutes: ss ? ss.queueMinutes : null,
      sessionId: ss ? ss.sessionId : null,
      isPlaying: ss ? !!ss.isPlaying : false,
      unlimitedCard: as ? as.unlimitedCard : null,
      time: as ? as.time : null,
      bodyText: document.body ? document.body.innerText.slice(0, 400) : '',
    };
  }

  window.__apcBridge = {
    ensureStyle,
    prepareWlcg,
    recoverStream,
    dispatchPointer,
    dispatchBatch,
    guardedDown,
    releaseAll,
    grabFrame,
    grabRaw,
    endRaw: () => closeTap(''),
    sendKey,
    tapKey,
    imeOpen,
    inputText,
    keyBack,
    status,
  };
  ensureStyle();
  installSingleTabHook();
  return 'installed';
})();
"""
