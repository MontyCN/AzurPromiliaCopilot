import os

import pytest

from tasks.combat.keywords import CharacterKit
from tasks.combat.rotation import MEMBER_DIR, MemberRotation, RotationValidationError, member_rotation

HEROES = sorted(int(name[:-5]) for name in os.listdir(MEMBER_DIR) if name.endswith('.yaml'))


@pytest.mark.parametrize('hero', HEROES)
def test_files(hero):
    # Each file loads, is of a character of the data and says where its order comes from
    profile = member_rotation(hero)
    assert CharacterKit.find(hero).cn in profile.name
    assert len(profile.source) > 20
    assert profile.steps[-1].action == 'attack'


def test_no_file():
    assert member_rotation(101014) is None


def test_file_checks(monkeypatch, tmp_path):
    from tasks.combat import rotation
    monkeypatch.setattr(rotation, 'MEMBER_DIR', str(tmp_path))
    texts = {
        1: 'name: a\ncharacter: 2\nsource: x\nsteps: [{action: attack}]',
        2: 'name: a\ncharacter: 2\nsteps: [{action: attack}]',
        3: 'name: a\ncharacter: 3\nsource: x\nsteps: [{action: swap}]',
        4: 'name: a\ncharacter: 4\nsource: x\nsteps: [{action: heavy}]',
        5: 'name: a\ncharacter: 5\nsource: x\nchain: [x]\nsteps: [{action: attack}]',
        6: 'name: a\ncharacter: 6\nsource: x\nresource: {name: a, max: 6, gain: {evade: 1}}\nsteps: [{action: attack}]',
    }
    for hero, text in texts.items():
        (tmp_path / f'{hero}.yaml').write_text(text)
        with pytest.raises(RotationValidationError):
            member_rotation.__wrapped__(hero)


def play(rotation, now, looks, **ready):
    """Looks of 0.25 s, every input sent and the skill / ultimate taken at once"""
    actions = []
    for _ in range(looks):
        now += 0.25
        step = rotation.next_action(now, **{k: v and k[:-6] not in actions for k, v in ready.items()})
        rotation.sent(step, now)
        actions.append(step.action)
        if step.action in ('skill', 'ultimate'):
            rotation.took(step.action, now)
    return now, actions


def test_yuanqiandai():
    rotation = MemberRotation(member_rotation(104001))
    rotation.arrive(entry=True)
    assert rotation.value == 2
    now, actions = play(rotation, 0., 1, skill_ready=True)
    assert actions == ['skill'] and rotation.value == 5
    # The heavy attack is held for its time, then the chain spends the 业火
    now, actions = play(rotation, now, 40)
    held = actions.index('attack')
    assert actions[:held] == ['heavy'] * held and held >= 2
    assert actions[held:held + 8] == ['attack'] * 8
    # After the chain another heavy attack
    assert actions[held + 8] == 'heavy'


def test_skill_waits_for_room_and_the_chain():
    rotation = MemberRotation(member_rotation(104001))
    rotation.arrive(entry=False)
    rotation.value = 5
    now, actions = play(rotation, 0., 9, skill_ready=True)
    assert actions[:8] == ['attack'] * 8 and actions[8] == 'heavy'


def test_dodge_and_hidden_hud():
    rotation = MemberRotation(member_rotation(104001))
    rotation.arrive(entry=True)
    rotation.took('ultimate', 10.)
    # The cut-in of 5 s: the quick heavy attack comes after it
    for k in range(20):
        rotation.hidden(10. + k * 0.25)
    assert rotation.busy(15.)
    step = rotation.next_action(15.)
    assert step.action == 'heavy'
    rotation.sent(step, 15.)
    assert rotation.holding(15.3)
    # A dodge breaks the hold: held again after it
    rotation.interrupted()
    assert not rotation.holding(15.4)
    assert rotation.next_action(15.6).action == 'heavy'
    # Never sent: given up, a switch is free again
    assert not rotation.busy(30.)
