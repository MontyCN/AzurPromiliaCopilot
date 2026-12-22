import pytest

from module.config.config_file import ConfigFile
from tasks.kibo.box_record import BoxKibo, BoxRecord
from tasks.kibo.keywords import KiboSpecies
from tasks.kibo.release import ReleasePolicy, protected, release_due, release_plan

GRADES = ('hp', 'atk', 'def', 'mdef', 'crit', 'spd')
BIRD = KiboSpecies.find('火花雀').id
IO = KiboSpecies.find('星云伊欧').id


def kibo(col=0, row=0, house=1, species=BIRD, grade='D', genes=('胆识·普通',), **kwargs):
    stats = {**{key: grade for key in GRADES}, **kwargs.pop('stats', {})}
    data = dict(score=4000 + col, level=1, reads=2, name=KiboSpecies.instances[species].cn, genes=list(genes))
    data.update(kwargs)
    return BoxKibo(house=house, row=row, col=col, species_id=species, stats=stats, **data)


def judged(tmp_path, rows, keep=1):
    record = BoxRecord(ConfigFile('apc', 'kibo_box', folder=str(tmp_path)))
    record.houses = {1: rows}
    record.judge(keep=keep)
    return record


class TestBoxRecord:
    def test_save_and_reads(self, tmp_path):
        record = judged(tmp_path, [])
        record.house_set(2, [kibo(house=2, reads=1)], now=100)
        record.save()
        again = BoxRecord(record.file)
        assert again.kibo == record.kibo and again.times[2] == 100
        # The same read again counts, another kibo in the slot starts over
        again.house_set(2, [kibo(house=2, reads=1)], now=200)
        assert again.kibo[0].reads == 2
        again.house_set(2, [kibo(house=2, reads=1, score=9)], now=300)
        assert again.kibo[0].reads == 1

    def test_due(self, tmp_path):
        record = judged(tmp_path, [])
        record.times = {1: 86400 * 9, 2: 86400}
        assert record.due([1, 2, 3], days=7, now=86400 * 10) == [3, 2]

    def test_report(self, tmp_path):
        main = kibo(0, species=IO, used=True, stats={'atk': 'C'})
        partner = kibo(1, species=IO, stats={'atk': 'A'})
        best = kibo(2, species=IO, stats={'atk': 'SS'})
        record = judged(tmp_path, [main, partner, best, kibo(3), kibo(4)])
        assert [k.verdict for k in record.kibo] == ['ordinary', 'partner', 'combat', 'ordinary', 'ordinary']
        assert [k.col for k in record.best()] == [2, 1]
        assert '01号小屋 1排3列 星云伊欧' in best.text()


class TestRelease:
    ON = ReleasePolicy(mode='always', keep_count=1)

    def test_off_by_default(self, tmp_path):
        rows = judged(tmp_path, [kibo(i) for i in range(5)]).kibo
        assert release_plan(rows, ReleasePolicy()).go == []
        assert not release_due(ReleasePolicy(), 600, 600)

    def test_nearly_full(self):
        policy = ReleasePolicy(mode='nearly_full', threshold=90)
        assert release_due(policy, 540, 600) and not release_due(policy, 539, 600)
        assert not release_due(policy, 0, 0)

    @pytest.mark.parametrize('change', [
        dict(locked=True), dict(crown=True), dict(shiny=True), dict(starlight=True), dict(rare=True), dict(used=True),
        dict(working=True), dict(reads=1), dict(level=30), dict(genes=['全能']), dict(genes=['乱码乱码']),
        dict(stats={'hp': ''}), dict(name='我的宝贝', species_id_=0),
    ])
    def test_never(self, tmp_path, change):
        """No setting lets one of these go"""
        change = dict(change)
        nameless = change.pop('species_id_', None) is not None
        one = kibo(0, **change)
        if nameless:
            one.species_id = 0
        rows = judged(tmp_path, [one] + [kibo(i) for i in range(1, 5)]).kibo
        policy = ReleasePolicy(mode='always', keep_count=1, grade_ceiling='SSS', per_run=99)
        assert protected(one)
        assert one not in release_plan(rows, policy).go

    def test_good_stat_with_a_bad_factor_stays(self, tmp_path):
        good = kibo(0, species=IO, stats={'atk': 'SS'}, genes=['好胜·普通', '鲁莽'])
        rows = judged(tmp_path, [good] + [kibo(i, species=IO) for i in range(1, 5)]).kibo
        plan = release_plan(rows, ReleasePolicy(mode='always', keep_count=1, grade_ceiling='SSS'))
        assert good not in plan.go and '攻击 SS' in plan.stay[good.slot]

    def test_count_kept(self, tmp_path):
        # The worst go first, the number kept of the species is left
        rows = judged(tmp_path, [kibo(0, grade='F'), kibo(1, grade='B'), kibo(2, grade='E'), kibo(3, grade='D')]).kibo
        assert [k.col for k in release_plan(rows, self.ON).go] == [0, 2, 3]
        assert [k.col for k in release_plan(rows, ReleasePolicy(mode='always', keep_count=3)).go] == [0]

    def test_choices(self, tmp_path):
        rows = judged(tmp_path, [kibo(i) for i in range(4)] + [kibo(5, stats={'hp': 'A'})]).kibo
        plan = release_plan(rows, self.ON)
        assert rows[-1] not in plan.go
        assert release_plan(rows, self.ON, families=[BIRD]).go == []
        assert release_plan(rows, ReleasePolicy(mode='always', keep_species=frozenset([BIRD]))).go == []
        assert len(release_plan(rows, ReleasePolicy(mode='always', keep_count=1, per_run=2)).go) == 2
