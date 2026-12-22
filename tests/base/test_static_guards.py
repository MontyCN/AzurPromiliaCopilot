"""Automated static code-quality guards and AchievementReward regression tests."""
from types import SimpleNamespace

import numpy as np

from dev_tools.check_apc import (
    check_box_coordinates,
    check_click_button_in_appear,
    check_no_sleep_in_tasks,
    check_ocr_discipline,
)


def test_no_click_button_passed_to_appear():
    errors = check_click_button_in_appear()
    assert not errors, '\n'.join(errors)


def test_no_forbidden_sleep_in_tasks():
    errors = check_no_sleep_in_tasks()
    assert not errors, '\n'.join(errors)


def test_no_invalid_box_coordinates():
    errors = check_box_coordinates()
    assert not errors, '\n'.join(errors)


def test_no_ocr_abuse_in_tasks(tmp_path):
    # 1. Full repository must pass all 5 ALAS / SRC OCR discipline checks with 0 violations
    errors = check_ocr_discipline()
    assert not errors, '\n'.join(errors)

    # 2. Verify check_ocr_discipline catches every banned OCR abuse pattern on synthetic files
    (tmp_path / 'tasks' / 'base').mkdir(parents=True)
    (tmp_path / 'tasks' / 'demo').mkdir(parents=True)
    (tmp_path / 'tasks' / 'base' / 'page.py').write_text(
        "from module.ocr.ocr import Ocr\nBAD_PAGE_OCR = Ocr((10, 10, 100, 40), name='BAD_PAGE_OCR')\n",
        encoding='utf-8',
    )
    (tmp_path / 'tasks' / 'base' / 'popup.py').write_text(
        "from module.ocr.ocr import Ocr\nOCR_NEW_FIXED_POPUP = Ocr((50, 20, 180, 60), name='OCR_NEW_FIXED_POPUP')\n",
        encoding='utf-8',
    )
    (tmp_path / 'tasks' / 'demo' / 'abuse.py').write_text(
        "from module.ocr.ocr import Ocr\n"
        "OCR_FULL = Ocr((0, 0, 1280, 720), name='OCR_FULL')\n"
        "OCR_UNNAMED = Ocr((10, 10, 120, 40))\n"
        "def run(img):\n"
        "    return Ocr((20, 20, 120, 50), name='OCR_INLINE').ocr_single_line(img)\n",
        encoding='utf-8',
    )
    caught = '\n'.join(check_ocr_discipline(tmp_path))
    assert 'tasks/base/page.py' in caught
    assert 'OCR_NEW_FIXED_POPUP' in caught
    assert 'OCR_FULL' in caught
    assert 'must specify `name=...`' in caught
    assert 'inside a function/loop' in caught


def test_achievement_rejects_clipped_milestone_and_closes_without_match_error(monkeypatch):
    from tasks.freebies import achievement as ach_mod

    # 1. Milestone validation rejects clipped OCR like 610/70 and accepts official 100..2200
    assert ach_mod.is_valid_achievement_milestone(70) is False
    assert ach_mod.is_valid_achievement_milestone(0) is False
    assert ach_mod.is_valid_achievement_milestone(700) is True
    assert ach_mod.is_valid_achievement_milestone(2200) is True

    # 2. When 成就奖励 modal has no 领取 (already claimed top rows), scrolls down then closes via
    #    click_interval(ACHIEVEMENT_REWARD_CLOSE) without calling .match() on ClickButton.
    state = {'modal': True, 'swipes': 0, 'clicks': []}

    class _FakeDev:
        image = np.zeros((720, 1280, 3), dtype=np.uint8)

        def click(self, btn):
            name = getattr(btn, 'name', str(btn))
            state['clicks'].append(name)
            if name == ach_mod.ACHIEVEMENT_REWARD_CLOSE.name:
                state['modal'] = False

        def swipe(self, p1, p2, name='SWIPE'):
            state['swipes'] += 1

    ar = ach_mod.AchievementReward.__new__(ach_mod.AchievementReward)
    ar.device = _FakeDev()
    ar.interval_timer = {}
    ar.loop = lambda timeout=30: iter(range(15))
    ar.handle_reward = lambda: False

    def _fake_appear(btn, interval=0, similarity=None):
        # Strictly verify appear() is NEVER called on a ClickButton
        assert hasattr(btn, 'match'), f'appear() called on non-template object: {btn!r}'
        if btn is ach_mod.ACHIEVEMENT_REWARD_CHECK:
            return state['modal']
        if btn is ach_mod.ACHIEVEMENT_CHECK:
            return not state['modal']
        return False

    ar.appear = _fake_appear
    ar.click_interval = lambda btn, interval=0: (ar.device.click(btn) or True)
    ar.interval_clear = lambda btn: None
    monkeypatch.setattr(ach_mod.OCR_ACHIEVEMENT_REWARD, 'matched_ocr', lambda img, word: [])
    monkeypatch.setattr(ach_mod.Timer, 'reached', lambda self: True)

    claimed = ar.achievement_claim_milestone()
    assert claimed is False
    assert state['swipes'] == 4
    assert ach_mod.ACHIEVEMENT_REWARD_CLOSE.name in state['clicks']
    assert state['modal'] is False
    assert SimpleNamespace  # keep import checked


def test_screen_text_is_compared_in_every_language(tmp_path):
    from dev_tools.check_cn_text import BASELINE, WORDS, check_cn_text
    errors = check_cn_text()
    assert not errors, '\n'.join(errors)

    for folder in ('module/base', 'tasks/demo', 'dev_tools'):
        (tmp_path / folder).mkdir(parents=True)
    (tmp_path / WORDS).write_text('{"铲除": ["取り除く"], "领取": ["受け取る"], "体力": ["体力"]}', encoding='utf-8')
    (tmp_path / 'tasks' / 'demo' / 'demo.py').write_text(
        "import re\n"
        "STATES = ('铲除', '领取')\n"
        "BOTH = ('铲除', '取り除く')\n"
        "class Demo:\n"
        "    def literal(self, image):\n"
        "        line = OCR_LINE.ocr_single_line(image).replace(' ', '')\n"
        "        return '铲除' in line\n"
        "    def constant(self, results):\n"
        "        return [r for r in results if any(state in r.ocr_text for state in STATES)]\n"
        "    def regex(self, text):\n"
        "        return re.search(r'领取(\\d+)', text)\n"
        "    def helper(self, text):\n"
        "        return has_word(text, '铲除')\n"
        "    def same_word(self, text):\n"
        "        return '体力' in text\n"
        "    def both(self, text):\n"
        "        return any(word in text for word in BOTH)\n"
        "    def converted(self, text):\n"
        "        text = to_cn(text).replace(' ', '')\n"
        "        return '铲除' in text\n"
        "    def reason(self, text):\n"
        "        return '铲除' in text  # cn-only: the CN channel\n"
        "    def other_value(self, name):\n"
        "        return name == '铲除'\n",
        encoding='utf-8',
    )
    errors = check_cn_text(tmp_path)
    assert [e.split('()')[0].split('Demo.')[1] for e in errors] == ['literal', 'constant', 'constant', 'regex']
    assert 'has_word()' in errors[0] and 'tasks/demo/demo.py:7' in errors[0]

    # what is known passes, what is fixed has to leave the list
    keys = [f'tasks/demo/demo.py::Demo.{key}' for key in
            ('literal::铲除', 'constant::铲除', 'constant::领取', 'regex::领取', 'gone::领取')]
    (tmp_path / BASELINE).write_text('# comment\n' + '\n'.join(keys) + '\n', encoding='utf-8')
    errors = check_cn_text(tmp_path)
    assert len(errors) == 1 and 'delete this line' in errors[0] and 'gone' in errors[0]
