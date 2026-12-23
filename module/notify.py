"""
Messages to the player's phone, set up on the card 通知 (task Notify). Nothing is sent until the player sets a channel.

    send(config, 'need_you', '奇波小屋满了', ['腾出一些位置'])
    notify_special_kibo(config, kind='shiny', species='小浮蝶', plane='新芽山谷', action='停在 40 米外')

Every event has its own switch, see EVENTS. The channel is one of CHANNELS with the key the player got from it, or,
with `Channel: onepush`, the YAML of Error.OnePushConfig that ALAS and SRC use too, for every other provider:

    provider: bark
    key: xxxxxx

A message that can not be sent is a line in the log, never an exception. The key never gets into the log.
"""
import logging
import math
import re
import threading
import time

import yaml
from alasio.logger import logger

# event -> its switch in the group Notify
EVENTS = {
    # APC stopped and waits for the player
    'stop': 'Stop',
    # A task was paused, or the game is away for longer; the others go on
    'pause': 'Pause',
    # Something only the player can do, APC goes on meanwhile
    'need_you': 'NeedYou',
    # 异色 / 闪光 / 星彩 / 珍迹
    'special_kibo': 'SpecialKibo',
    'report': 'Report',
}
# Channel -> its onepush provider, the param of `Key`, the param of `Target` ('' if it has no use), whether it needs one
CHANNELS = {
    'bark': ('bark', 'device_key', 'base_url', False),
    'serverchan': ('serverchanturbo', 'sctkey', '', False),
    'pushplus': ('pushplus', 'token', '', False),
    'wechatwork': ('wechatworkbot', 'key', '', False),
    'dingtalk': ('dingtalk', 'token', 'secret', False),
    'lark': ('lark', 'webhook', 'keyword', False),
    'telegram': ('telegram', 'token', 'userid', True),
    'discord': ('discord', 'webhook', '', False),
    'ntfy': ('ntfy', 'topic', 'url', False),
}
NTFY_URL = 'https://ntfy.sh'
# Seconds a message may take, onepush itself sets no limit
SEND_TIMEOUT = 20

# The same special kibo within 35 m is one message per result in 12 hours
SHINY_NOTIFY_TTL = 12 * 3600
SHINY_NOTIFY_MERGE_M = 35.0
_SHINY_NOTIFIED = {}
KIBO_KIND_TEXT = {
    'shiny': ('异色', 'Shiny'),
    'glitter': ('闪光', 'Glittering'),
    'star': ('星彩', 'Star-coloured'),
    'rare': ('珍迹', 'Rare'),
    '': ('特殊', 'Special'),
}
KIBO_RESULT_TEXT = {
    'caught': ('已收服', 'caught'),
    'escaped': ('逃走了', 'got away'),
    'left': ('已离开，没有攻击', 'left alone, not attacked'),
    'timeout': ('等不到你，已离开', 'waited in vain, left'),
}


def reset_shiny_notify_cache():
    """Clear the memory of the special kibo already reported (for tests)."""
    _SHINY_NOTIFIED.clear()


def _setting(config, arg, default=None):
    """
    A setting of the card 通知, `default` for a config without one (older, or of a test)
    """
    cross_get = getattr(config, 'cross_get', None)
    if cross_get is None:
        return getattr(getattr(config, 'Notify', None), arg, default)
    return cross_get('Notify', 'Notify', arg, default=default)


def notify_lang(config):
    """
    Returns:
        str: 'zh-CN' or 'en-US', the language of the messages
    """
    return _setting(config, 'Language', 'zh-CN')


def text(lang, zh, en):
    return en if lang == 'en-US' else zh


def channel_config(config):
    """
    Args:
        config (Config | str): A str is a onepush YAML already

    Returns:
        str: The onepush YAML of the channel, '' if the player set none
    """
    if isinstance(config, str):
        return config
    channel = CHANNELS.get(_setting(config, 'Channel', 'onepush'))
    if channel is None:
        # The YAML of the debug settings, `provider: null` in a new config
        if hasattr(config, 'cross_get'):
            content = config.cross_get('Device', 'Error', 'OnePushConfig') or ''
        else:
            content = getattr(getattr(config, 'Error', None), 'OnePushConfig', '') or ''
        return content if _load_yaml(content).get('provider') else ''
    provider, key_param, target_param, target_needed = channel
    key = str(_setting(config, 'Key', '') or '').strip()
    target = str(_setting(config, 'Target', '') or '').strip()
    if not key or target_needed and not target:
        return ''
    data = {'provider': provider, key_param: key}
    if target_param and target:
        data[target_param] = target
    if provider == 'ntfy':
        data.setdefault('url', NTFY_URL)
    return yaml.safe_dump(data, allow_unicode=True)


def send(config, event, title, lines):
    """
    Send a message of an event, unless its switch is off or there is no channel.

    Args:
        config (Config | str): A str is a onepush YAML, with every event on
        event (str): Key of EVENTS
        title (str):
        lines (list[str]):

    Returns:
        bool: If sent
    """
    try:
        if not _setting(config, EVENTS[event], True):
            return False
        channel = channel_config(config)
        if not channel:
            return False
        name = getattr(config, 'config_name', '') or ''
        lines = [line for line in lines if line]
        if name:
            lines.append(text(notify_lang(config), f'配置：{name}', f'Config: {name}'))
        sent = bool(handle_notify(channel, title=title, content='\n'.join(lines)))
    except Exception as e:
        logger.warning(f'Notify {event} error: {type(e).__name__}')
        return False
    if sent:
        logger.info(f'Notify {event}: {title}')
    return sent


def _kibo_seen(config, kind, species, plane, position, result, now):
    """
    Whether this kibo was reported with this result already. It is often known in two steps, a marker of the map without
    a name and then its plate: an empty kind, species or position matches any, and is filled in.

    Returns:
        tuple[bool, dict | None, list]: If reported, the row to remember, the rows of the config
    """
    rows = _SHINY_NOTIFIED.setdefault(getattr(config, 'config_name', '') or '', [])
    rows[:] = [row for row in rows if now - row['time'] < SHINY_NOTIFY_TTL]
    new = {'time': now, 'kind': kind, 'species': species, 'plane': plane, 'result': result,
           'position': tuple(float(v) for v in position) if position is not None else None}
    for row in rows:
        if row['result'] != result or row['plane'] != plane:
            continue
        if any(row[k] and new[k] and row[k] != new[k] for k in ('kind', 'species')):
            continue
        if row['position'] and new['position'] and math.dist(row['position'], new['position']) > SHINY_NOTIFY_MERGE_M:
            continue
        for k in ('kind', 'species', 'position'):
            row[k] = row[k] or new[k]
        return True, None, rows
    return False, new, rows


# Names of the directions, clockwise from the north
DIRECTIONS = (('北', 'north'), ('东北', 'northeast'), ('东', 'east'), ('东南', 'southeast'),
              ('南', 'south'), ('西南', 'southwest'), ('西', 'west'), ('西北', 'northwest'))


def place_hint(lang, plane, position):
    """
    Where a position is as a player finds it on the map: coordinates alone say nothing in the game.

    Args:
        lang (str): Language of the message
        plane (str): Name of the map
        position (tuple[float, float]): World (x, z)

    Returns:
        str: The nearest teleport by its name in the game, how far and which way from it, '' if there is none
    """
    from module.base.lang import game_lang
    from tasks.map.bigmap.bigmap import nearest_teleport
    try:
        teleport = nearest_teleport(plane, position)
    except Exception as e:
        logger.info(f'No place for {plane!r}: {type(e).__name__}')
        return ''
    if teleport is None:
        return ''
    x, z = position[0] - teleport.landing[0], position[1] - teleport.landing[1]
    way = DIRECTIONS[round(math.degrees(math.atan2(x, z)) / 45) % 8]
    name = teleport.text(game_lang())
    metres = math.hypot(x, z)
    return text(lang, f'「{name}」{way[0]}边约 {metres:.0f} 米', f'about {metres:.0f} m {way[1]} of {name}')


def notify_special_kibo(config, *, kind, species='', plane='', position=None, action='', wait_until=None, result='',
                        screenshot='', name='', now=None):
    """
    Report a special kibo at once, it is never part of the daily report. Whether a kind is reported or caught without a
    word is the caller's policy, the switch SpecialKibo turns all of them off.

    Args:
        config (Config):
        kind (str): 'shiny' 异色, 'glitter' 闪光, 'star' 星彩, 'rare' 珍迹, '' unknown
        species (str): Its name, '' if unknown
        plane (str): Name of the map
        position (tuple[float, float] | None): World (x, z)
        action (str): What APC does now
        wait_until (float | None): Unix time until which APC waits for the player there
        result (str): '' while it is open, then 'caught', 'escaped', 'left', 'timeout'
        screenshot (str): A capture that is masked already
        name (str): How to call it, default kind and species
        now (float | None): For tests

    Returns:
        bool: If sent
    """
    now = time.time() if now is None else float(now)
    try:
        lang = notify_lang(config)
        seen, row, rows = _kibo_seen(config, kind, species, plane, position, result, now)
        if seen:
            return False
        kind_text = text(lang, *KIBO_KIND_TEXT.get(kind, KIBO_KIND_TEXT['']))
        name = name or text(lang, f'{kind_text}{species or "奇波"}', f'{kind_text} {species or "kibo"}')
        place = plane or text(lang, '未知地图', 'unknown map')
        if position is not None:
            hint = place_hint(lang, plane, position) if plane else ''
            place = f'{place} ({float(position[0]):.0f}, {float(position[1]):.0f})'
            if hint:
                place += text(lang, '，', ', ') + hint
        if result:
            head = text(lang, *KIBO_RESULT_TEXT.get(result, (result, result)))
            title = text(lang, f'{name}：{head}', f'{name}: {head}')
        else:
            title = text(lang, f'发现{name}', f'{name} found')
        if plane:
            title = text(lang, f'{title}（{plane}）', f'{title} ({plane})')
        lines = [text(lang, f'位置：{place}', f'Place: {place}')]
        if action:
            lines.append(text(lang, f'APC：{action}', f'APC: {action}'))
        if wait_until:
            clock = time.strftime('%H:%M', time.localtime(wait_until))
            lines.append(text(lang, f'等你到：{clock}', f'Waits for you until: {clock}'))
        if screenshot:
            lines.append(text(lang, f'截图（在电脑上）：{screenshot}', f'Capture (on the computer): {screenshot}'))
    except Exception as e:
        logger.warning(f'Special kibo notify error: {type(e).__name__}: {e}')
        return False
    if not send(config, 'special_kibo', title, lines):
        return False
    rows.append(row)
    return True


def _split_label(label):
    """
    Args:
        label (str): '异色森彩灵蝶', '珍迹奇波', '异色/特殊头目 利牙虎'

    Returns:
        tuple[str, str]: kind and species
    """
    label = str(label or '')
    kind = next((k for k, (zh, _) in KIBO_KIND_TEXT.items() if k and zh in label), '')
    species = re.sub(r'异色|闪光|星彩|珍迹|特殊|头目|奇波|[/\s]', '', label)
    return kind, species


def notify_shiny(config, *, label, plane='', position=None, action='', screenshot='', result='', now=None):
    """
    notify_special_kibo() for a caller that has the name in one text, e.g. '异色森彩灵蝶'.

    Args:
        result (str): Of notify_special_kibo(), for an English message: a Chinese one has it in the label

    Returns:
        bool: If sent
    """
    kind, species = _split_label(label)
    if notify_lang(config) == 'en-US':
        # The kind and the default action in English, the label is Chinese
        species = species.replace('（已抓到）', '')
        return notify_special_kibo(
            config, kind=kind, species=species, plane=str(plane or ''), position=position, result=result,
            action=action or 'not attacked, please come and catch it', screenshot=screenshot, now=now)
    return notify_special_kibo(
        config, kind=kind, species=species, plane=str(plane or ''), position=position,
        action=action or '没有攻击它，请尽快上线收服', screenshot=screenshot, name=str(label or ''), now=now)


def _load_yaml(content):
    config = {}
    try:
        for item in yaml.safe_load_all(content):
            if isinstance(item, dict):
                config.update(item)
    except yaml.YAMLError:
        logger.error('Fail to load onepush config, skip sending')
        return {}
    return config


def _refused(response):
    """
    Services answer HTTP 200 with an error in the body for a wrong key.

    Args:
        response (requests.Response | None): None if onepush could not reach the service

    Returns:
        str: What is wrong, '' if the message was taken
    """
    if response is None:
        return 'no connection to the service'
    status = getattr(response, 'status_code', 200)
    try:
        body = response.json()
    except Exception:
        body = None
    if not isinstance(body, dict):
        body = {}
    message = next((str(body[k]) for k in ('message', 'msg', 'errmsg', 'description', 'StatusMessage')
                    if body.get(k)), '')
    if not 200 <= status < 300:
        return f'HTTP {status} {message}'.strip()
    if body.get('errcode') or body.get('code') not in (None, 0, 200, '0', '200') or body.get('ok') is False:
        return message or 'refused by the service'
    return ''


def handle_notify(_config, **kwargs):
    """
    Args:
        _config (str): A onepush YAML
        **kwargs: title, content

    Returns:
        bool: If sent
    """
    config = _load_yaml(_config)
    provider_name = config.pop('provider', None)
    if provider_name is None:
        logger.info('No provider specified, skip sending')
        return False
    provider_name = str(provider_name)
    secrets = [str(v) for v in config.values() if isinstance(v, (str, int)) and len(str(v)) >= 6]

    try:
        from onepush import get_notifier
        from onepush.exceptions import OnePushException
        from onepush.providers.custom import Custom
    except ImportError:
        logger.error('onepush is not installed, skip sending')
        return False
    # It prints the address it calls, with the key in it
    logging.getLogger('onepush').setLevel(logging.CRITICAL + 1)

    result = {}

    def work():
        try:
            result['response'] = notifier.notify(**config)
        except Exception as e:
            result['error'] = e

    try:
        notifier = get_notifier(provider_name)
        config.update(kwargs)
        for key in notifier.params['required']:
            # bark takes `key` for `device_key`
            if key not in config and not (key == 'device_key' and 'key' in config):
                logger.warning(f"Notifier {notifier.name} require param '{key}' but not provided")

        if isinstance(notifier, Custom):
            if 'method' not in config or config['method'] == 'post':
                config['datatype'] = 'json'
            if not isinstance(config.get('data'), dict):
                config['data'] = {}
            config['data'].update({k: kwargs[k] for k in ('title', 'content') if k in kwargs})
        if provider_name.lower() == 'gocqhttp' and config.get('access_token'):
            config['token'] = config['access_token']

        thread = threading.Thread(target=work, name='notify', daemon=True)
        thread.start()
        thread.join(SEND_TIMEOUT)
        if thread.is_alive():
            problem = f'no answer in {SEND_TIMEOUT} s'
        elif 'error' in result:
            raise result['error']
        else:
            problem = _refused(result.get('response'))
    except OnePushException as e:
        problem = str(e)
    except Exception as e:
        # No traceback: the values of the frames it shows hold the key
        problem = f'{type(e).__name__}: {e}'
    if problem:
        for secret in secrets:
            problem = problem.replace(secret, '***')
        logger.warning(f'Push notify failed: {problem}')
        return False
    logger.info('Push notify success')
    return True
