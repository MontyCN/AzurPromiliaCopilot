from tasks.kibo.box_rules import KiboRecord
from tasks.kibo.keywords import KiboSpecies
from tasks.kibo.value import STAT_ATTR, ValueContext, judge

PLAIN = dict(hp='C', atk='C', crit='C', spd='C', mdef='C')
PLAIN['def'] = 'C'


def kibo(name='星云伊欧', genes=('好胜·普通',), **grades):
    """星云伊欧: the game recommends 攻击 and 暴击率"""
    return KiboRecord(species_id=0, species_name=name, stats={**PLAIN, **grades}, genes=list(genes))


def test_stat_ids():
    recommended = {attr for s in KiboSpecies.instances.values() for attr in s.attr_recommend}
    assert recommended == set(STAT_ATTR.values())


class TestJudge:
    def test_special(self):
        value = judge(KiboRecord(species_id=0, species_name='异色小浮蝶', is_shiny=True))
        assert value.verdict == 'special' and value.lock
        # 全能 is a 闪光因子
        assert judge(kibo(genes=['全能'])).verdict == 'special'

    def test_combat(self):
        # SS of a recommended stat is enough, even beside a bad factor
        value = judge(kibo(atk='SS', genes=['好胜·普通', '鲁莽']))
        assert value.verdict == 'combat' and '攻击 SS' in value.reasons
        # of another stat it is not
        assert judge(kibo(hp='SSS')).verdict == 'ordinary'
        # two S need a good factor
        assert judge(kibo(atk='S', crit='S')).verdict == 'ordinary'
        assert judge(kibo(atk='S', crit='S', genes=['好胜·优良'])).verdict == 'combat'
        assert judge(kibo(atk='S', genes=['好胜·优良'])).verdict == 'ordinary'

    def test_overload_is_the_upper_left_stat(self):
        # 电锯螳: 超限强度 and 攻击
        assert judge(kibo('电锯螳', spd='SS')).verdict == 'combat'
        assert judge(kibo('电锯螳', mdef='SS')).verdict == 'ordinary'

    def test_unknown_is_never_ordinary(self):
        assert judge(kibo('我的宝贝')).verdict == 'unknown'
        assert judge(kibo(atk='')).verdict == 'unknown'
        assert judge(kibo(genes=[])).verdict == 'unknown'
        assert judge(kibo(genes=['乱码乱码乱码'])).verdict == 'unknown'
        assert not judge(kibo(atk='')).lock

    def test_just_caught(self):
        # The notice of a catch gives a name, the showcase its factors too
        value = judge(KiboRecord(species_id=500185, stats=None, genes=[]))
        assert value.verdict == 'unknown'
        value = judge(KiboRecord(species_id=0, species_name='星云伊欧', stats=None, genes=['好胜·优良', '开朗·普通']))
        assert value.verdict == 'unknown' and value.reasons[0] == '因子 好胜·优良'

    def test_partner(self):
        main = kibo(atk='C', crit='A')
        better, equal, best = kibo(atk='B'), kibo(hp='S'), kibo(atk='A')
        context = ValueContext.of([main, better, equal, best], used=[main])
        value = judge(best, context)
        assert value.verdict == 'partner' and value.lock
        # It is one, but no grade to lock a kibo for
        value = judge(better, context)
        assert value.verdict == 'partner' and not value.lock
        assert judge(equal, context).verdict == 'ordinary'
        # Another form is no partner
        other = kibo('电锯螳', atk='S')
        assert judge(other, ValueContext.of([main, other, other], used=[main])).verdict == 'ordinary'

    def test_last(self):
        one = kibo()
        assert judge(one, ValueContext.of([one])).verdict == 'last'
        assert judge(one, ValueContext.of([one, one, one], keep=2)).verdict == 'ordinary'
        assert judge(one, ValueContext.of([one, one], keep=2)).verdict == 'last'
