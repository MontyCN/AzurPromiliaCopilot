import math
import re

import cv2
import numpy as np
import pytest
from alasio.testing.screenshot import image

from assets.combat.objective.asset import OBJECTIVE_CHECK
from tasks.combat.marker_walk import dungeon_marker
from tasks.combat.objective import match_objective, objective_action, read_objective
from tasks.training.training import Training
from tests.combat.test_combat_manual import fighter


class TestObjectiveLine:
    @image('combat/objective_switch.webp')
    def test_switch_step(self, main: Training):
        # 入门训练 入场技/留场技, its first step (live 12-17)
        assert main.match_white(OBJECTIVE_CHECK)
        objective = read_objective(main.device.image)
        assert (objective.done, objective.total) == (0, 1)
        assert objective.keyword is not None and objective.keyword.key == 'dungeon_show_86'
        assert objective_action(objective.text).move == 'switch'

    @image('combat/objective_walk.webp')
    def test_walk_step(self, main: Training):
        # 使用传送阵，继续前进
        objective = read_objective(main.device.image)
        assert objective.keyword is not None and objective.keyword.key == 'dungeon_show_19'
        assert objective_action(objective.text).move == 'walk'
        marker = dungeon_marker(main.device.image)
        # Out of view on the left (the chevron beside it), held on the ellipse
        assert marker is not None and marker.distance == 19
        assert marker.side == 'left' and marker.bearing < -45

    @image('combat/marker_held.webp')
    def test_marker_held(self, main: Training):
        # Out of view on the right, held on the ellipse with a chevron
        marker = dungeon_marker(main.device.image)
        assert marker is not None and marker.distance == 8
        assert marker.side == 'right' and marker.bearing > 45


class TestApproach:
    """前往调查 of a fight by hand"""

    @staticmethod
    def frame(point=None):
        """The start of a fight, its marker "15m" at (657, 222), moved to `point`"""
        out = cv2.cvtColor(cv2.imread('collection/combat/manual_approach.webp'), cv2.COLOR_BGR2RGB)
        if point is not None:
            marker = out[204:264, 627:689].copy()
            out[204:264, 627:689] = 90
            x, y = point[0] - 30, point[1] - 18
            out[y:y + 60, x:x + 62] = marker
        return out

    def fight(self, *frames):
        main = fighter(*frames)
        # The step of Combat, fighter() puts a counter in its place
        del main.combat_manual_step
        main.combat_manual_reset()
        main.approach_walk_reset()
        return main

    def test_ahead(self):
        main = self.fight(self.frame())
        main.combat_manual_step()
        assert main.joystick.moves == [('steer', 2, True)]

    @pytest.mark.parametrize('point, side', [
        # 危机讨伐 V and VI, 12-22: she ran straight ahead there, the distance went from 19 m to 59 m
        ((1051, 326), 1), ((1018, 263), 1), ((917, 186), 1), ((905, 180), 1), ((875, 167), 1),
        ((224, 367), -1), ((247, 438), -1)])
    def test_held_turns_the_view(self, point, side):
        main = self.fight(self.frame(point))
        main.combat_manual_step()
        assert main.joystick.moves == [('turn', 45 * side)]

    def test_no_finger_left_on_the_joystick(self):
        main = self.fight(self.frame())
        main.combat_manual_step()
        assert main.joystick.point is not None
        main.approach_walk_end()
        assert main.joystick.point is None


class TestObjectiveWords:
    def test_lessons_of_battle_training(self):
        cases = {
            '切换角色，施放留场型星携技 0/1': ('switch', None),
            '切换至西芙莉雅，并施放入场型星携技 0/1': ('switch', '西芙莉雅'),
            '施放米蒂的星决技，获得3枚雷印记 0/1': ('ultimate', None),
            '敌人攻击时，在恰当的时机进行闪避，触发完美闪避 0/1': ('react', 'dodge'),
            '敌人攻击时，在恰当的时机进行防御，触发完美招架 0/1': ('react', 'parry'),
            '攻击角斗蜥，削弱架势槽至第2个合击点，再次触发星结合击 0/1': ('kibo', None),
            '普攻第四/五段后，长按攻击键施放重击第三型 0/1': ('heavy', 4),
            '连按攻击键触发持续攻击，期间长按攻击键，施放派生重击 0/1': ('heavy', 4),
            '施放普攻第三段后，长按攻击键，蓄力段数达到三段后施放 0/1': ('charge', 3),
            '连按攻击键，直至施放完普攻最后一段 0/1': ('chain', None),
        }
        for text, (move, arg) in cases.items():
            action = objective_action(text)
            assert (action.move, action.arg) == (move, arg), text
            assert match_objective(text) is not None, text

    def test_jp_lines_read_as_their_cn_row(self):
        # A line of the JP client is matched to its words row in JP and classified by the row's CN words
        from module.base.lang import set_game_lang
        from tasks.combat.keywords import DungeonObjective
        from tasks.combat.objective import FIELDS, Objective
        set_game_lang('jp')
        try:
            checked = 0
            for keyword in DungeonObjective.instances.values():
                if not keyword.jp or keyword.jp == keyword.cn or '{0}/{1}' not in keyword.jp:
                    continue
                line = keyword.jp.replace('{0}/{1}', '0/1')
                if FIELDS.search(line):
                    continue
                found = match_objective(line)
                assert found is not None, line
                objective = Objective(text=line, keyword=found)
                cn = objective_action(keyword.cn.replace('{0}/{1}', '0/1'))
                jp = objective_action(objective.words)
                assert (cn and (cn.move, cn.arg)) == (jp and (jp.move, jp.arg)), line
                checked += 1
            assert checked >= 20
            # 切换角色，施放入场型星携技 on the JP client (dungeon_show_86)
            found = match_objective('キャラクターを切り替え、星閃スキル・登場を発動する 0/1')
            assert found is not None and found.key == 'dungeon_show_86'
            assert objective_action(Objective(text='', keyword=found).words).move == 'switch'
            # In the CN client the line is read as it is
            set_game_lang('cn')
            assert match_objective('キャラクターを切り替え、星閃スキル・登場を発動する 0/1') is None
        finally:
            set_game_lang('cn')

    def test_jp_switch_step_on_screen(self):
        # 挑戦目標 キャラクターを切り替え、星閃スキル・登場を発動する 0/1 (JP 12-19), the move of its CN row
        import cv2

        from module.base.lang import set_game_lang
        from module.base.button import get_button
        set_game_lang('jp')
        try:
            frame = cv2.cvtColor(cv2.imread('collection/combat/jp_objective_switch.webp'), cv2.COLOR_BGR2RGB)
            assert get_button(OBJECTIVE_CHECK).templates[-1].lang == 'jp'
            objective = read_objective(frame)
            assert objective.keyword.key == 'dungeon_show_86' and (objective.done, objective.total) == (0, 1)
            assert objective_action(objective.words).move == 'switch'
        finally:
            set_game_lang('cn')

    def test_jp_line_by_its_words(self):
        # 転送ポイントを使って先へ進む of the JP client (live 12-19, read with ボ / で for ポ / て at times)
        for text in ('転送ポイントを使って先へ進む', '転送ボイントを使って先へ進む', '転送ポイントを使で先へ進む'):
            assert objective_action(text).move == 'walk', text

    def test_two_moves_in_one_step(self):
        action = objective_action('施放派生重击后，施放强化星鸣技 0/1')
        assert (action.move, action.arg, action.skill_first, action.skill_after) == ('heavy', 4, False, True)
        # The effect of the skills is what makes the charge a direct one
        action = objective_action('施放星鸣技、星决技后，立即长按攻击键，直接施放三段蓄力重击 0/1')
        assert (action.move, action.skill_first) == ('charge', True)
        assert not objective_action('施放重击获得「缘结值」，直到获得「与君结缘」效果 0/1').skill_after
        # The special of the kibo, alone and with the skill
        action = objective_action('施放奇波特技，获得1枚印记 0/1')
        assert (action.move, action.skill_first) == ('special', False)
        action = objective_action('施放炎晶甲的奇波特技与忒拉拉的星鸣技，获得2枚火印记 0/2')
        assert (action.move, action.skill_first) == ('special', True)

        # A JP line that misses the table is read by its words
        assert objective_action('キボ特殊スキルを発動し、刻印を1つ獲得する').move == 'special'

    def test_every_row_is_found(self):
        from module.base.lang import set_game_lang
        from tasks.combat.keywords import DungeonObjective
        for lang in ('cn', 'jp'):
            set_game_lang(lang)
            try:
                for keyword in DungeonObjective.instances.values():
                    line = re.sub(r'\{\d+\}', '1', keyword.text(lang)).replace('\n', '')
                    found = match_objective(line)
                    assert found is not None and found.text(lang) == keyword.text(lang), line
            finally:
                set_game_lang('cn')

    def test_plain_fight(self):
        assert objective_action('击败敌人波次 0/2') is None
        assert objective_action('试试让雷属性的米蒂攻击冰属性的霜刃狼 0/1') is None


class TestTechniques:
    @image('combat/joint_button.webp')
    def test_joint_button(self, main: Training):
        from assets.combat.objective.asset import FIGHT_JOINT
        assert main.appear(FIGHT_JOINT)

    @image('combat/row_next_stage.webp')
    def test_row_next_stage(self, main: Training):
        from assets.combat.objective.asset import INTERACT_DUNGEON_ROW
        assert main.appear(INTERACT_DUNGEON_ROW)

    @image('combat/row_end_lesson.webp')
    def test_row_end_lesson(self, main: Training):
        from assets.combat.objective.asset import INTERACT_DUNGEON_ROW
        assert main.appear(INTERACT_DUNGEON_ROW)

    def test_lunge(self):
        import cv2

        from tasks.combat.technique import CombatTechnique

        def load_image(file):
            return cv2.cvtColor(cv2.imread(file), cv2.COLOR_BGR2RGB)

        class Device:
            image = None

        tech = CombatTechnique()
        tech.device = Device()
        for name, lunge in (('lunge_before', False), ('lunge', True)):
            tech.device.image = load_image(f'collection/combat/{name}.webp')
            assert tech.tech_lunge() is lunge, name


class TestWindUp:
    def test_stages(self):
        import cv2

        from tasks.combat.technique import wind_up

        # 闪避反制's wolf, live 12-17: a large ring, a small one ~0.25 s before the cross, the cross (the red flash)
        for name, stage in (('windup_far', 'far'), ('windup_ring', 'ring'), ('windup_cross', 'cross'),
                            ('lunge_before', '')):
            image = cv2.cvtColor(cv2.imread(f'collection/combat/{name}.webp'), cv2.COLOR_BGR2RGB)
            assert wind_up(image) == stage, name
            assert wind_up(image, color='gold') in ('', 'far'), name

    def test_fire_is_no_wind_up(self):
        import cv2

        from tasks.combat.technique import wind_up

        # 恒溯 VI's 炎鬃霸主 (orange fur) and a fire burst, live 12-18: no ring, no cross
        for name in ('windup_fire_fur', 'windup_fire_fur2', 'windup_fire_burst'):
            image = cv2.cvtColor(cv2.imread(f'collection/combat/{name}.webp'), cv2.COLOR_BGR2RGB)
            assert wind_up(image) in ('', 'far'), name


class TestObjectiveJP:
    @image('combat/jp_objective_switch.webp')
    def test_check(self, main: Training):
        from module.base.lang import set_game_lang
        set_game_lang('jp')
        try:
            assert main.match_white(OBJECTIVE_CHECK)
        finally:
            set_game_lang('cn')


def test_jp_lines_by_their_words():
    # As a line of a newer client is read that the table does not have (live 12-19)
    line = 'キャラクターを切り替え、星閃スキル・登場と星閃スキル・持続を同時に発動する'
    assert objective_action(line).move == 'switch'
    assert objective_action('エネミーが攻撃する時、タイミングを合わせて回避し、ジャスト回避を発動する').arg == 'dodge'


@pytest.mark.parametrize('sky', [(150, 205, 245), (120, 190, 240), (60, 90, 70)])
def test_marker_before_the_sky(sky):
    # 12-23, 10402: the glow is one with a blue sky. Drawn, the frames of the fight show the nickname
    from tasks.combat import marker_walk
    from tasks.story.marker import MarkerIcon
    rgb, mask, (dx, dy) = MarkerIcon.of(marker_walk.DUNGEON_MARKER_TYPE).templates[0]
    random = np.random.default_rng(0)
    image = np.zeros((720, 1280, 3), np.uint8)
    image[:380], image[380:] = sky, (70, 130, 60)
    image = np.clip(image + random.normal(0, 3, image.shape), 0, 255).astype(np.uint8)
    empty = image.copy()
    h, w = rgb.shape[:2]
    # Its light is as blue as the sky
    cv2.circle(image, (518, 357), 17, (150, 205, 245), -1)
    x, y = round(518 - dx - w / 2), round(357 - dy - h / 2)
    np.copyto(image[y:y + h, x:x + w], rgb, where=mask > 0)
    marker = dungeon_marker(image)
    assert marker is not None and math.dist(marker.point, (518, 357)) < 4
    assert dungeon_marker(empty) is None
