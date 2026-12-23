import threading
import time
from types import SimpleNamespace

import yaml

import module.notify as notify_mod
from module.notify import (
    CHANNELS, EVENTS, channel_config, handle_notify, notify_shiny, notify_special_kibo, place_hint,
    reset_shiny_notify_cache, send)


def test_notify_shiny_formats_dedups_and_respects_ttl(monkeypatch):
    reset_shiny_notify_cache()
    sent = []

    def fake_handle(cfg, **kwargs):
        sent.append((cfg, kwargs))
        return True

    monkeypatch.setattr(notify_mod, 'handle_notify', fake_handle)
    cfg = SimpleNamespace(
        config_name='apc',
        Error=SimpleNamespace(OnePushConfig='provider: bark\nkey: secret'),
    )

    # 1. First sighting sends immediately with rich Chinese title, location, action and screenshot
    ok = notify_shiny(
        cfg,
        label='异色森彩灵蝶',
        plane='新芽山谷',
        position=(-301.2, 24.4),
        action='已零攻击立刻撤退保护，等待你上线收服',
        screenshot='log/bug/shiny_boss_1.png',
        now=1000.0,
    )
    assert ok is True
    assert len(sent) == 1
    assert '异色森彩灵蝶' in sent[0][1]['title']
    assert '新芽山谷' in sent[0][1]['title']
    assert '(-301, 24)' in sent[0][1]['content']
    assert 'log/bug/shiny_boss_1.png' in sent[0][1]['content']

    # 2. Same shiny within 35 m & 12 h is deduplicated (no phone spam)
    ok2 = notify_shiny(
        cfg,
        label='异色森彩灵蝶',
        plane='新芽山谷',
        position=(-295.0, 30.0),
        now=1600.0,
    )
    assert ok2 is False
    assert len(sent) == 1

    # 3. Different location (> 35 m away) sends a new alert
    ok3 = notify_shiny(
        cfg,
        label='异色森彩灵蝶',
        plane='新芽山谷',
        position=(-100.0, 200.0),
        now=1700.0,
    )
    assert ok3 is True
    assert len(sent) == 2

    # 4. After 12 h TTL expires, original spot alerts again
    ok4 = notify_shiny(
        cfg,
        label='异色森彩灵蝶',
        plane='新芽山谷',
        position=(-301.0, 24.0),
        now=1000.0 + notify_mod.SHINY_NOTIFY_TTL + 10.0,
    )
    assert ok4 is True
    assert len(sent) == 3

    # 5. Missing / empty OnePushConfig silently no-ops
    empty_cfg = SimpleNamespace(config_name='apc', Error=SimpleNamespace(OnePushConfig=''))
    assert notify_shiny(empty_cfg, label='异色奇波', plane='新芽山谷', now=2000.0) is False
    assert len(sent) == 3

    # 6. Provider exceptions never crash the calling task
    def boom(cfg, **kwargs):
        raise RuntimeError('network down')

    monkeypatch.setattr(notify_mod, 'handle_notify', boom)
    assert notify_shiny(cfg, label='珍迹奇波', plane='弗利斯城邦', position=(10.0, 20.0), now=3000.0) is False
    reset_shiny_notify_cache()


def test_field_combat_notify_shiny_boss_helper(monkeypatch):
    from tasks.combat.field import FieldCombat

    reset_shiny_notify_cache()
    sent = []
    monkeypatch.setattr(notify_mod, 'handle_notify', lambda cfg, **kw: sent.append(kw) or True)

    fake = SimpleNamespace(
        config=SimpleNamespace(
            config_name='apc',
            Error=SimpleNamespace(OnePushConfig='provider: bark\nkey: test'),
        ),
        minimap=SimpleNamespace(plane=100000, position=(-301.2, 24.4)),
    )
    ok = FieldCombat._notify_shiny_boss(fake, '异色森彩灵蝶', shot='log/bug/shiny.png', shiny_action='abort')
    assert ok is True
    assert len(sent) == 1
    assert '异色森彩灵蝶' in sent[0]['title']
    assert '新芽山谷' in sent[0]['title']
    assert '撤退保护' in sent[0]['content']
    assert 'log/bug/shiny.png' in sent[0]['content']
    reset_shiny_notify_cache()


def _config(monkeypatch, sent, **settings):
    """A config whose card 通知 has these settings, and a phone that keeps the messages in `sent`"""
    from module.config.config import Config

    reset_shiny_notify_cache()
    monkeypatch.setattr(notify_mod, 'handle_notify', lambda cfg, **kw: sent.append(kw) or True)
    config = Config('template', task='Notify')
    for arg, value in settings.items():
        config.cross_set('Notify', 'Notify', arg, value)
    return config


class TestChannel:
    def test_nothing_is_sent_without_a_channel(self, monkeypatch):
        sent = []
        config = _config(monkeypatch, sent)
        assert channel_config(config) == ''
        for event in EVENTS:
            assert send(config, event, 'title', ['line']) is False
        # A key that was not entered, a chat id that is missing
        for settings in ({'Channel': 'bark'}, {'Channel': 'telegram', 'Key': '123:abc'}):
            config = _config(monkeypatch, sent, **settings)
            assert send(config, 'stop', 'title', []) is False
        assert sent == []

    def test_channels_give_what_onepush_requires(self, monkeypatch):
        from onepush import get_notifier

        for channel, (provider, key, *_) in CHANNELS.items():
            config = _config(monkeypatch, [], Channel=channel, Key=' key-of-the-player ', Target='more')
            data = yaml.safe_load(channel_config(config))
            assert data['provider'] == provider and data[key] == 'key-of-the-player'
            required = set(get_notifier(provider).params['required']) - {'title', 'content'}
            assert required <= set(data), channel

    def test_the_yaml_of_the_debug_settings_still_works(self, monkeypatch):
        config = _config(monkeypatch, [])
        config.cross_set('Device', 'Error', 'OnePushConfig', 'provider: bark\nkey: abc')
        assert yaml.safe_load(channel_config(config)) == {'provider': 'bark', 'key': 'abc'}

    def test_every_event_has_its_switch(self, monkeypatch):
        for event, arg in EVENTS.items():
            sent = []
            config = _config(monkeypatch, sent, Channel='bark', Key='k')
            assert send(config, event, 'on', []) is True
            config.cross_set('Notify', 'Notify', arg, False)
            assert send(config, event, 'off', []) is False
            assert [kw['title'] for kw in sent] == ['on']


class TestSpecialKibo:
    def test_two_steps_are_one_message_and_the_result_another(self, monkeypatch):
        sent = []
        config = _config(monkeypatch, sent, Channel='bark', Key='k')
        spot = {'plane': '新芽山谷', 'position': (10., 20.)}
        # The marker of the map has no name, then the plate gives it
        assert notify_special_kibo(config, kind='', now=100., **spot) is True
        assert notify_special_kibo(config, kind='shiny', species='小浮蝶', now=160., **spot) is False
        # Known by now: another one at the same place is another message
        assert notify_special_kibo(config, kind='shiny', species='迅狼', now=170., **spot) is True
        assert notify_special_kibo(config, kind='shiny', species='小浮蝶', result='caught', now=200., **spot) is True
        assert [kw['title'] for kw in sent] == [
            '发现特殊奇波（新芽山谷）', '发现异色迅狼（新芽山谷）', '异色小浮蝶：已收服（新芽山谷）']

    def test_message(self, monkeypatch):
        sent = []
        config = _config(monkeypatch, sent, Channel='bark', Key='k', Language='en-US')
        notify_special_kibo(config, kind='rare', plane='新芽山谷', position=(1., 2.), action='waits 40 m away',
                            wait_until=time.time(), screenshot='log/a.png')
        content = sent[0]['content']
        assert sent[0]['title'] == 'Rare kibo found (新芽山谷)'
        assert '(1, 2)' in content and 'waits 40 m away' in content and 'log/a.png' in content
        assert time.strftime('%H:') in content

    def test_place_from_the_nearest_teleport(self, monkeypatch):
        # Coordinates are nowhere in the game (#65)
        near = (-220.018 + 30, -611.864 + 30)
        assert place_hint('zh-CN', '新芽山谷', near) == '「狼嚎平原·星脉节点」东北边约 42 米'
        assert place_hint('en-US', '新芽山谷', (near[0] - 60, near[1] - 30)) == 'about 30 m west of 狼嚎平原·星脉节点'
        monkeypatch.setattr('module.base.lang.game_lang', lambda: 'jp')
        assert '遠吠え平原・星脈ノード' in place_hint('zh-CN', '新芽山谷', near)
        # A map the data does not have: the message goes out without it
        assert place_hint('zh-CN', '某地', near) == ''
        sent = []
        config = _config(monkeypatch, sent, Channel='bark', Key='k', Language='zh-CN')
        assert notify_special_kibo(config, kind='rare', plane='新芽山谷', position=near)
        assert '(-190, -582)，「' in sent[0]['content']
        assert notify_special_kibo(config, kind='rare', plane='某地', position=near)
        assert '位置：某地 (-190, -582)\n' in sent[1]['content'] + '\n'

    def test_a_message_that_failed_is_tried_again(self, monkeypatch):
        config = _config(monkeypatch, [], Channel='bark', Key='k')
        monkeypatch.setattr(notify_mod, 'handle_notify', lambda cfg, **kw: False)
        assert notify_special_kibo(config, kind='star', species='迅狼') is False
        monkeypatch.setattr(notify_mod, 'handle_notify', lambda cfg, **kw: True)
        assert notify_special_kibo(config, kind='star', species='迅狼') is True


class TestHandleNotify:
    KEY = 'player-key-123'

    def _send(self, monkeypatch, answer):
        """What handle_notify() makes of an answer of the service, and its log"""
        from alasio.logger import logger
        from onepush.providers.bark import Bark

        def notify(self, **kwargs):
            if isinstance(answer, Exception):
                raise answer
            return answer

        monkeypatch.setattr(Bark, 'notify', notify)
        with logger.mock_capture_writer() as capture:
            sent = handle_notify(f'provider: bark\nkey: {self.KEY}', title='t', content='c')
            return sent, capture.concat()

    def _answer(self, status, body):
        def read():
            if body is None:
                raise ValueError
            return body
        return SimpleNamespace(status_code=status, json=read)

    def test_answers(self, monkeypatch):
        assert self._send(monkeypatch, self._answer(200, {'code': 200, 'message': 'success'}))[0] is True
        assert self._send(monkeypatch, self._answer(204, None))[0] is True
        assert self._send(monkeypatch, self._answer(200, {'errcode': 0, 'errmsg': 'ok'}))[0] is True
        # HTTP 200 with an error, a wrong key, no connection
        assert self._send(monkeypatch, self._answer(200, {'errcode': 93000, 'errmsg': 'invalid webhook'}))[0] is False
        assert self._send(monkeypatch, self._answer(400, {'code': 400, 'message': 'no device'}))[0] is False
        assert self._send(monkeypatch, None)[0] is False

    def test_the_key_never_gets_into_the_log(self, monkeypatch):
        sent, log = self._send(monkeypatch, RuntimeError(f'https://service.invalid/{self.KEY}/push'))
        assert sent is False
        assert 'RuntimeError' in log and self.KEY not in log

    def test_a_service_that_hangs(self, monkeypatch):
        from onepush.providers.bark import Bark

        release = threading.Event()
        monkeypatch.setattr(Bark, 'notify', lambda self, **kw: release.wait(10))
        monkeypatch.setattr(notify_mod, 'SEND_TIMEOUT', 0.05)
        assert handle_notify('provider: bark\nkey: k', title='t', content='c') is False
        release.set()


class TestTestMessage:
    def test_button(self, monkeypatch):
        import tasks.tool.notify as tool

        sent = []
        monkeypatch.setattr(tool, 'handle_notify', lambda cfg, **kw: sent.append(kw) or True)
        assert tool.Notify(_config(monkeypatch, [])).run() is False
        assert sent == []
        # Sent whatever the switches say: it is about the channel
        config = _config(monkeypatch, [], Channel='bark', Key='k', **{arg: False for arg in EVENTS.values()})
        config.init_task()
        assert tool.Notify(config).run() is True
        assert 'APC' in sent[0]['title']


def test_shiny_in_english(monkeypatch):
    reset_shiny_notify_cache()
    sent = []
    monkeypatch.setattr(notify_mod, 'handle_notify', lambda cfg, **kwargs: sent.append(kwargs) or True)
    cfg = SimpleNamespace(config_name='apc', Error=SimpleNamespace(OnePushConfig='provider: bark\nkey: secret'),
                          Notify=SimpleNamespace(Language='en-US'))
    assert notify_shiny(cfg, label='珍迹奇波 星云伊欧', plane='新芽山谷', action='looking for it')
    assert notify_shiny(cfg, label='珍迹奇波 星云伊欧（已抓到）', plane='新芽山谷', result='caught')
    assert [row['title'] for row in sent] == ['Rare 星云伊欧 found (新芽山谷)', 'Rare 星云伊欧: caught (新芽山谷)']
    assert 'APC: looking for it' in sent[0]['content']
