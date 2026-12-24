from tasks.combat.keywords import CharacterKit, CombatSkill, Element, ElementMark, KiboSpecial


class TestKits:
    def test_kit(self):
        kit = CharacterKit.find(101003)
        assert kit.cn == '寒悠悠' and (kit.element, kit.sub_element, kit.position) == (1, 4, 4)
        assert kit.position_name == '增幅' and kit.swap == 'exit'
        assert kit.skill('ultimate').sp_cost == 100
        assert kit.skill('skill').cool_down == 24000
        assert kit.swap_skill.id == 10100322
        assert kit.slot('dodge_forward').slot == 101 and kit.slot('dodge_back').slot == 102
        assert kit.limit_evade == kit.slot('limit_evade').skill
        assert kit.element_keyword.cn == '火属性'
        assert kit.portraits and kit.portraits[0][0] == 101003
        assert kit.portraits[0][1].startswith('assets/combat/icons/')

    def test_avatars_and_swaps(self):
        assert CharacterKit.find(199001).gender == 'female' and CharacterKit.find(199002).gender == 'male'
        assert CharacterKit.find(101003).gender == ''
        assert CharacterKit.find(101010).swap == 'entry'
        assert all(kit.swap in ('entry', 'exit') for kit in CharacterKit.instances.values())


class TestSkills:
    def test_texts(self):
        skill = CombatSkill.find(10100312)
        assert skill.cn == '花照夜'
        # Level 2 says the same as level 1 with other values: the text is kept once
        assert skill.level(2).text_level == 1
        assert skill.description(2) == skill.description(1) and skill.description(1).startswith('【星鸣技】')
        assert skill.icon_file.startswith('assets/combat/icons/')

    def test_a_text_is_kept_once(self):
        for skill in CombatSkill.instances.values():
            texts = [text for _, text in skill.descriptions]
            assert len(set(texts)) == len(texts), skill
            assert {lv.text_level for lv in skill.levels} - {0} == {level for level, _ in skill.descriptions}, skill
            if texts:
                # What the readers of the top level take (team_plan, team_guide)
                assert skill.description(skill.levels[-1].level) == texts[-1], skill
        # A trait whose text the tables hold under a key below zero
        assert '蓄力' in CombatSkill.find(520168).cn
        assert CombatSkill.find(520168).descriptions

    def test_kibo_and_elements(self):
        special = KiboSpecial.find(500115)
        assert special.signature == (50011502,) and special.button_icon.endswith('_battle.png')
        assert special.button_icon_file.startswith('assets/combat/icons/')
        assert CombatSkill.find(50011502).sp_cost == 100
        fire = Element.find(1)
        assert fire.against(6) == -2500 and fire.against(5) == 2500 and fire.against(1) == 0
        # The marks have their own ids: 火印记 is 3, 风印记 1 for the element 2 风
        assert fire.mark.cn == '火印记' and fire.mark.id == 3
        assert ElementMark.find('风印记').element == 2
