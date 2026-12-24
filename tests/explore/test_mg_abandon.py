"""End a failed challenge through its own HUD: 重新挑战 -> the exact 放弃挑战 dialog -> no HUD."""
from types import SimpleNamespace

import pytest

from module.base.button import ClickButton
from tasks.explore.minigames import runner, tiles

LINK = ClickButton((27, 320, 117, 342), name='MG_RESTART_LINK')


class Ui:
    def __init__(self, monkeypatch, dialog_ok=True, hud_stays=False):
        self.state = 'hud'
        self.clicks = []
        self.hud_stays = hud_stays
        self.device = SimpleNamespace(image=object(), click=self.click)
        monkeypatch.setattr(tiles, '_tile_reset_dialog', lambda image: dialog_ok)

    mg_abandon_challenge = runner.WorldMinigames.mg_abandon_challenge

    def loop(self, skip_first=False, timeout=None):
        return range(12)

    def is_in_main(self):
        return self.state != 'dialog'

    def _mg_restart_link(self):
        return LINK if self.state == 'hud' else None

    def click_interval(self, button, interval=5):
        self.device.click(button)
        return True

    def click(self, button):
        self.clicks.append(getattr(button, 'name', str(button)))
        if button is LINK:
            self.state = 'dialog'
        elif self.state == 'dialog':
            self.state = 'hud' if self.hud_stays else 'clear'

    def appear(self, button, **kw):
        return self.state == 'dialog' and getattr(button, 'name', '') != 'POPUP_CONFIRM'


@pytest.mark.usefixtures('slow_looks')
def test_failed_rescue_is_given_up_through_the_exact_dialog(monkeypatch):
    ui = Ui(monkeypatch)
    assert ui.mg_abandon_challenge()
    assert ui.clicks == ['MG_RESTART_LINK', 'MG_BOWLING_LEAVE']


def test_unknown_dialog_is_cancelled_not_confirmed(monkeypatch):
    ui = Ui(monkeypatch, dialog_ok=False)
    assert not ui.mg_abandon_challenge()
    assert 'MG_BOWLING_LEAVE' not in ui.clicks and ui.clicks[-1] == 'POPUP_CANCEL'


@pytest.mark.usefixtures('slow_looks')
def test_a_rescue_that_restarts_at_its_trigger_counts_as_ended(monkeypatch):
    # 02:01:55: back at the cage, the HUD came straight back after the confirmed 放弃挑战.
    ui = Ui(monkeypatch, hud_stays=True)
    assert ui.mg_abandon_challenge()
    assert ui.clicks == ['MG_RESTART_LINK', 'MG_BOWLING_LEAVE']


@pytest.mark.usefixtures('slow_looks')
def test_no_hud_no_action(monkeypatch):
    ui = Ui(monkeypatch)
    ui.state = 'clear'
    assert ui.mg_abandon_challenge()
    assert ui.clicks == []


def test_exit_dialog_in_both_languages():
    for text in ('是否要放弃当前挑战', '是否退出当前挑战？', '現在の挑戦を諦めますか？',
                 '現在のチャレンジを終了しますか？'):
        assert runner._CHALLENGE_EXIT_RE.search(text)
    for text in ('ゲームを終了しますか？', 'ログイン画面に戻ります。よろしいですか？', '退出游戏'):
        assert not runner._CHALLENGE_EXIT_RE.search(text)
    assert runner._VIEW_IDX_RE.fullmatch('視点03').group(1) == '3'


def test_reset_dialog_in_both_languages(monkeypatch):
    def dialog(*rows):
        ocr = SimpleNamespace(detect_and_ocr=lambda image: [SimpleNamespace(ocr_text=row) for row in rows])
        monkeypatch.setattr(runner, 'OCR_MG_DIALOG', ocr)
        return tiles._tile_reset_dialog(None)

    assert dialog('放弃挑战', '是否要放弃当前挑战', '取消', '放弃挑战')
    assert dialog('挑戦放棄', 'X', '現在の挑戦を諦めますか？', 'キャンセル', '挑戦放棄')
    assert not dialog('挑戦放棄', '現在のステージを本当に終了しますか？', 'キャンセル', '挑戦放棄')
