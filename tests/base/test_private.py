"""
The nickname on the pages after 危机讨伐 and the phone number on the login banner, on kept frames and in the log.
The name and the number are invented and painted on.
"""
import os
import zipfile
from collections import deque
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np
import pytest
from alasio.base.image.imfile import image_decode, image_load
from alasio.device.base import DeviceBase
from alasio.ext import env
from alasio.ext.path import PathStr

from module.base import private
from module.base.frames import save_frame
from module.base.redact import redact
from module.exception import GameStuckError
from module.base.private import PRIVACY_AREAS, privacy_mask
from module.main import Scheduler
from module.ocr.ocr import Ocr
from tasks.base.rescue import read_dialog

NAME = 'Wanderer'
PHONE = '123****4567'
ROOT = os.path.join(os.path.dirname(__file__), '../../collection')
PAGES = {'crisis/mvp.webp': 0, 'crisis/result.webp': 1, 'combat/jp_crisis_result.webp': 1}


@pytest.fixture(autouse=True)
def names(monkeypatch):
    monkeypatch.setattr(private, '_names', set())
    return private._names


@pytest.fixture
def logged(monkeypatch):
    """Everything that is logged"""
    from alasio.logger import logger
    lines = []
    for level in ('info', 'warning', 'attr'):
        monkeypatch.setattr(logger, level, lambda *args, **kwargs: lines.append(f'{args} {kwargs}'))
    return lines


def page(file):
    """The page with the invented name on its plate"""
    image = image_load(os.path.join(ROOT, file)).copy()
    x1, y1, x2, y2 = private.RESULT_PLATES[PAGES[file]]
    image[y1:y2, x1:x2] = 30
    cv2.putText(image, NAME, (x1 + 60, y2 - 9), cv2.FONT_HERSHEY_SIMPLEX, 0.75, (240, 240, 240), 2, cv2.LINE_AA)
    return image


def login_banner(file='login/title.webp', up=0):
    """
    Args:
        file (str): What is behind the banner
        up (int): Pixels it is still, or again, above its place
    """
    image = image_load(os.path.join(ROOT, file)).copy()
    layer = np.zeros((160, 1280, 4), dtype=np.uint8)
    cv2.rectangle(layer, (131, 46), (1148, 114), (242, 242, 242, 255), -1)
    cv2.rectangle(layer, (930, 60), (1120, 102), (247, 229, 103, 255), -1)
    cv2.putText(layer, PHONE, (212, 90), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (40, 40, 40, 255), 2)
    layer = layer[up:]
    solid = layer[..., 3] > 0
    image[:layer.shape[0]][solid] = layer[..., :3][solid]
    return image


@pytest.mark.parametrize('up', [0, 25, 50, 65])
@pytest.mark.parametrize('file', ['login/title.webp', 'login/resource_update.webp', 'base/world_day.webp'])
def test_login_banner_is_masked(tmp_path, monkeypatch, file, up):
    monkeypatch.setattr(env, 'PROJECT_ROOT', PathStr(str(tmp_path)))
    image = login_banner(file, up)
    # Where the number is
    y1, y2, x1, x2 = max(66 - up, 0), 96 - up, 205, 420
    assert np.ptp(image[y1:y2, x1:x2]) > 150
    assert privacy_mask(image)[y1:y2, x1:x2].max() == 0
    assert image_load(save_frame(image, 'rescue', 'BACK'))[y1:y2, x1:x2].max() == 0
    assert np.ptp(image[y1:y2, x1:x2]) > 150, 'the screenshot itself is untouched'


def test_only_the_login_banner_is_one():
    """Its area is a sixth of every page: it stays readable on all the others"""
    for image, name in golden_frames():
        assert not private.is_login_banner(image), name


def test_phone_number_is_not_logged(logged):
    """The lines of `logged` are from before redact()"""
    assert redact(f"['{PHONE}', '欢迎回来']") == "['***', '欢迎回来']"
    for text in ('10*1000', "['***'] 你好", '2026-12-23 07:28:31.456', '**** 12'):
        assert redact(text) == text
    assert PHONE not in read_dialog(login_banner())
    assert PHONE not in str(logged)


def test_screens_kept_by_the_tasks_are_masked(tmp_path, monkeypatch):
    """12-23: they had only the UID blacked out, the nickname in the damage row was on them"""
    from types import SimpleNamespace

    from tasks.combat import boss_catch
    from tasks.home.base import HomeUI
    from tasks.home.labour import HomeLabour
    monkeypatch.setattr(env, 'PROJECT_ROOT', PathStr(str(tmp_path)))
    white = np.full((720, 1280, 3), 255, dtype=np.uint8)
    task = SimpleNamespace(device=SimpleNamespace(image=white))
    HomeUI.bug_capture(task, 'demo')
    HomeLabour.labour_dialog_capture(task)
    boss_catch.mask_and_save_boss_screenshot(white)
    files = sorted(tmp_path.joinpath('log').rglob('*.webp'))
    assert len(files) == 3
    for file in files:
        image = image_load(str(file))
        for x1, y1, x2, y2 in PRIVACY_AREAS:
            assert image[y1 + 3:y2 - 3, x1 + 3:x2 - 3].max() < 8, file.name
        assert image[200, 640].min() > 240
    assert white.min() == 255


@pytest.mark.parametrize('file', PAGES)
def test_plate_is_masked_on_every_kept_frame(tmp_path, monkeypatch, file):
    monkeypatch.setattr(env, 'PROJECT_ROOT', PathStr(str(tmp_path)))
    image = page(file)
    x1, y1, x2, y2 = private.RESULT_PLATES[PAGES[file]]
    assert image[y1:y2, x1:x2].max() > 200
    assert privacy_mask(image)[y1:y2, x1:x2].max() == 0
    # 12-23 07:28: the frame of the rescue has its own masks
    assert image_load(save_frame(image, 'rescue', 'BACK'))[y1:y2, x1:x2].max() == 0
    assert image[y1:y2, x1:x2].max() > 200, 'the screenshot itself is untouched'


def test_released_templates_do_not_matter(tmp_path, monkeypatch):
    """Tasks release their templates; the check neither reads the disk again nor fails"""
    from module.base.button import release_buttons
    release_buttons()
    monkeypatch.setattr(env, 'PROJECT_ROOT', PathStr(str(tmp_path)))
    assert private.result_plate(page('crisis/mvp.webp')) == private.RESULT_PLATES[0]
    assert private.result_plate(np.zeros((100, 100, 3), dtype=np.uint8)) is None


@pytest.mark.parametrize('file', ['combat/result.webp', 'combat/defeat.webp', 'weekly/settlement.webp',
                                  'combat/chest.webp', 'base/world_day.webp'])
def test_other_pages_are_kept(file):
    image = image_load(os.path.join(ROOT, file))
    assert private.result_plate(image) is None
    x1, y1, x2, y2 = private.RESULT_PLATES[0]
    assert np.array_equal(privacy_mask(image)[y1:y2, x1:x2], image[y1:y2, x1:x2])


def test_dialog_reading_skips_the_plate(logged):
    text = read_dialog(page('crisis/mvp.webp'))
    assert NAME not in text
    assert any('OCR_DIALOG' in line for line in logged) and NAME not in str(logged)


@pytest.mark.parametrize('file', ['crisis/mvp.webp', 'crisis/result.webp'])
def test_name_is_learned_without_a_line(logged, names, file):
    assert private.learn_from_plate(page(file))
    assert names == {NAME}
    assert NAME not in str(logged)
    # From here on no text recognition logs it, wherever the game shows it
    x1, y1, x2, y2 = private.RESULT_PLATES[PAGES[file]]
    assert NAME in Ocr((x1, y1, x2, y2), name='Reply').ocr_single_line(page(file))
    assert 'Reply' in str(logged) and NAME not in str(logged)


def test_hide_names(names):
    for text in ('Lv.51 ' + NAME, 'Al', '旅人甲', 'X', '1234', '', None):
        private.learn_name(text)
    assert names == {NAME, 'Al', '旅人甲'}
    assert private.hide_names(f'[{NAME!r}] 你好旅人甲。Also Al') == "['***'] 你好***。Also ***"
    assert private.hide_names(f'x {NAME} 旅人甲'.encode()) == b'x *** ***'


def test_error_zip_has_no_name(tmp_path, monkeypatch):
    """12-23 07:28: readable under MVP and in the line of OCR_DIALOG"""
    class Device:
        screenshot_deque_iter = DeviceBase.screenshot_deque_iter
        # The second frame is not recognised, the page fades out
        screenshot_deque = deque({'time': datetime.now(), 'image': image} for image in (
            page('crisis/mvp.webp'), np.full((720, 1280, 3), 255, dtype=np.uint8)))

    class Stuck(Scheduler):
        def Stuck(self):
            from alasio.logger import logger
            logger.info(f'[OCR_DIALOG 1.133s] {NAME}')
            raise GameStuckError('Wait too long')
    monkeypatch.setattr(env, 'PROJECT_ROOT', PathStr.new(str(tmp_path)))
    monkeypatch.setattr('alasio.base.scheduler.scheduler.interruptable_sleep', lambda second: True)
    scheduler = Stuck('template')
    scheduler.__dict__['device'] = Device()
    scheduler._run_task('Stuck')
    file, = tmp_path.joinpath('log', 'error').glob('*.zip')
    with zipfile.ZipFile(file) as archive:
        log = archive.read('log.txt').decode()
        assert '[OCR_DIALOG 1.133s] ***' in log and NAME not in log
        images = [image_decode(np.frombuffer(archive.read(name), dtype=np.uint8))
                  for name in archive.namelist() if name.endswith('.webp')]
    assert len(images) == 2
    x1, y1, x2, y2 = private.RESULT_PLATES[0]
    assert all(image[y1:y2, x1:x2].max() == 0 for image in images)


def test_team_card_of_the_player(logged, names, monkeypatch):
    from alasio.testing.screenshot_device import ScreenshotDevice

    from module.config.config import Config
    from tasks.tool.team import AVATAR, TeamSet
    texts = iter(['末音', NAME, '夏儿'])
    monkeypatch.setattr('module.ocr.ocr.OCR_MODEL', type('Model', (), {'rec': lambda self, image: (next(texts), 1.)})())
    monkeypatch.setattr(TeamSet, 'team_cell_has_card', lambda self, r, c: r == 0 and c < 3)
    main = TeamSet(Config('template'), device=ScreenshotDevice(np.zeros((720, 1280, 3), dtype=np.uint8)))
    assert [card.name for card in main.team_cards_read(names=True)] == ['末音', AVATAR, '夏儿']
    assert '末音' in str(logged) and NAME not in str(logged)
    assert names == {NAME}


def golden_frames():
    """
    Yields:
        tuple[np.ndarray, str]: The full screenshots of the repository
    """
    for folder in ('collection', 'docs'):
        for path in sorted(Path(ROOT).parent.joinpath(folder).rglob('*')):
            if path.suffix in ('.webp', '.png'):
                image = image_load(str(path))
                if image.shape == (720, 1280, 3):
                    yield image, f'{path.parent.name}/{path.name}'


def test_no_golden_frame_has_a_readable_plate():
    """The frames of the repository are public"""
    from module.ocr.models import OCR_MODEL
    pages = []
    for image, name in golden_frames():
        plate = private.result_plate(image)
        if plate is None:
            continue
        pages.append(name)
        x1, y1, x2, y2 = plate
        middle = (x1 + x2) // 2
        assert image[y1 + 4:y2 - 4, middle - 45:middle + 45].max() == 0, f'{name}: the nickname is not masked'
        assert OCR_MODEL.rec(image[y1:y2, x1:x2])[0].strip() == '', f'{name}: text is left on the plate'
    assert set(PAGES) <= set(pages)


# How the pages with a name are told, whatever the language and however dark: a frame and a part of it without text
LANDMARKS = {
    'menu': ('base/menu.webp', (110, 92, 390, 122), 0.7),
    'team': ('combat/setup.webp', (640, 590, 1190, 622), 0.85),
    'duel_first': ('kiboduel/first_pick.webp', (570, 190, 710, 330), 0.8),
    'duel_fight': ('kiboduel/battle.webp', (1230, 20, 1262, 52), 0.8),
}
UID, MENU, DAMAGE, TEAM, DUEL_PREP, DUEL_FIRST, DUEL_FIGHT = PRIVACY_AREAS
# Where the three names of a team are in TEAM
TEAM_NAMES = ((655, 815), (826, 986), (997, 1157))
# Frames from before 12-05, their mask is narrower. Looked at on 12-23: it covers the whole name
NARROW = {f'kiboduel/{name}.webp': (170, 10, 240, 34)
          for name in ('battle_field0', 'battle_hand7', 'lesson_bubble', 'lesson_drag')}


def black(image, area, edge=7):
    """If the area is masked; the older masks are some pixels smaller"""
    x1, y1, x2, y2 = area
    return image[y1 + edge:y2 - edge, x1 + edge:x2 - edge].max() < 8


def damage_row(image):
    """If the combat HUD has its row "1P <nickname> <damage>": white letters on a dark blue pill"""
    # Without its round ends
    badge = image[288:300, 52:79].astype(int)
    blue = np.abs(badge - (56, 82, 153)).max(axis=2) < 20
    ends = blue[:, :4].mean() > 0.6 and blue[:, -4:].mean() > 0.6
    return bool(ends and (badge.min(axis=2) > 150).mean() > 0.05)


def test_no_golden_frame_has_a_readable_privacy_area():
    """12-23: six public frames had the nickname, in the damage row, on the duel pages"""
    from assets.kiboduel.asset import DUEL_EDIT
    from module.base.button import get_button
    from module.ocr.models import OCR_MODEL
    from tasks.combat.keywords import CharacterKit
    from tasks.planner.model import AVATAR
    characters = {name for kit in CharacterKit.instances.values() if kit.cn != AVATAR for name in (kit.cn, kit.jp)}
    parts = {}
    for page_name, (file, (x1, y1, x2, y2), least) in LANDMARKS.items():
        part = image_load(os.path.join(ROOT, file))[y1:y2, x1:x2]
        parts[page_name] = cv2.cvtColor(part, cv2.COLOR_RGB2GRAY), (x1, y1, x2, y2), least
    areas = {'menu': MENU, 'duel_first': DUEL_FIRST, 'duel_fight': DUEL_FIGHT}
    found = {name: [] for name in (*LANDMARKS, 'duel_prep')}
    for image, name in golden_frames():
        assert black(image, UID), f'{name}: UID'
        assert not damage_row(image), f'{name}: nickname in the damage row'
        if get_button(DUEL_EDIT).match(image):
            found['duel_prep'].append(name)
            assert black(image, DUEL_PREP), f'{name}: nickname on the prep page of the duel'
        for page_name, (part, (x1, y1, x2, y2), least) in parts.items():
            look = cv2.cvtColor(image[y1 - 3:y2 + 3, x1 - 3:x2 + 3], cv2.COLOR_RGB2GRAY)
            if look.std() < 1 or cv2.matchTemplate(look, part, cv2.TM_CCOEFF_NORMED).max() < least:
                continue
            found[page_name].append(name)
            if page_name in areas:
                assert black(image, NARROW.get(name, areas[page_name])), f'{name}: nickname, {page_name}'
                continue
            for x1, x2 in TEAM_NAMES:
                text = OCR_MODEL.rec(image[TEAM[1] + 4:TEAM[3] - 4, x1:x2])[0].strip()
                # No message with the text: the log of the CI is public
                known = len(text) < 2 or any(len(text) == len(character) and sum(
                    a != b for a, b in zip(text, character)) <= 1 for character in characters)
                assert known, f'{name}: the name at {x1} is nobody of the game'
    assert 'combat/setup.webp' in found['team'] and 'combat/jp_setup_page.webp' in found['team']
    assert 'base/menu.webp' in found['menu'] and 'kiboduel/prep_ready.webp' in found['duel_prep']
    assert {'kiboduel/first_pick.webp', 'kiboduel/jp_duel_guide_first.webp'} <= set(found['duel_first'])
    assert {'kiboduel/battle.webp', 'kiboduel/jp_duel_guide_next.webp'} <= set(found['duel_fight'])


def test_damage_row_is_seen():
    """The check of the frames above, with an invented name"""
    image = image_load(os.path.join(ROOT, 'combat/hud_standby.webp')).copy()
    assert not damage_row(image)
    cv2.rectangle(image, (22, 283), (256, 304), (70, 115, 170), -1)
    cv2.rectangle(image, (50, 285), (79, 303), (56, 82, 153), -1)
    cv2.putText(image, '1P', (57, 300), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (240, 240, 240), 2)
    cv2.putText(image, NAME, (84, 300), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (240, 240, 240), 1)
    assert damage_row(image)
