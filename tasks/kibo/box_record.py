"""
What the 奇波盘点 read of 奇波小屋: config/<config name>.kibo_box.json, every kibo of every house with its verdict.

    record = BoxRecord.for_config(self.config)
    record.house_set(3, rows)
    record.judge(used, keep=1)
    record.save()
    for kibo in record.best(20):
        ...
"""
import time
from dataclasses import asdict, dataclass, field, fields
from typing import Dict, Iterable, List, Sequence, Tuple

from module.config.config_file import ConfigFile
from tasks.kibo.box_rules import KiboRecord
from tasks.kibo.value import COMBAT, PARTNER, SPECIAL, UNKNOWN, ValueContext, grade_rank, judge

# Verdicts of the report, in its order
REPORT_VERDICTS = (SPECIAL, COMBAT, PARTNER)


@dataclass
class BoxKibo:
    house: int
    row: int
    col: int
    # The number under the kibo: a slot that still shows it holds the same kibo, it is not read again
    score: int = 0
    species_id: int = 0
    name: str = ''
    level: int = 0
    stats: Dict[str, str] = field(default_factory=dict)
    genes: List[str] = field(default_factory=list)
    shiny: bool = False
    starlight: bool = False
    rare: bool = False
    crown: bool = False
    locked: bool = False
    # Carried by a character, or on duty in the homestead
    used: bool = False
    working: bool = False
    # Times it was read with the same result
    reads: int = 0
    verdict: str = UNKNOWN
    reasons: List[str] = field(default_factory=list)

    @property
    def slot(self) -> Tuple[int, int, int]:
        return self.house, self.row, self.col

    def kibo_record(self) -> KiboRecord:
        return KiboRecord(
            species_id=self.species_id, species_name=self.name, is_shiny=self.shiny, is_starlight=self.starlight,
            is_rare=self.rare, has_crown=self.crown, is_locked=self.locked, is_in_team=self.used,
            is_working=self.working, stats=dict(self.stats), genes=list(self.genes), level=self.level)

    def same_read(self, other: 'BoxKibo') -> bool:
        """If two reads tell the same kibo: everything a decision rests on"""
        return all(getattr(self, name) == getattr(other, name) for name in (
            'score', 'species_id', 'name', 'level', 'stats', 'genes', 'shiny', 'starlight', 'rare'))

    def text(self) -> str:
        where = f'{self.house:02d}号小屋 {self.row + 1}排{self.col + 1}列'
        return f'{where} {self.name} Lv.{self.level}: {"，".join(self.reasons)}'


class BoxRecord:
    def __init__(self, file: ConfigFile):
        self.file = file
        data = file.load()
        names = {f.name for f in fields(BoxKibo)}
        # House -> kibo of it, house -> unix time of the last full look
        self.houses: Dict[int, List[BoxKibo]] = {}
        self.times: Dict[int, int] = {}
        for house, row in (data.get('houses') or {}).items():
            self.times[int(house)] = int(row.get('time', 0))
            self.houses[int(house)] = [BoxKibo(**{k: v for k, v in kibo.items() if k in names})
                                       for kibo in row.get('kibo') or []]

    @classmethod
    def for_config(cls, config) -> 'BoxRecord':
        return cls(ConfigFile(config, 'kibo_box'))

    def save(self):
        self.file.save({'houses': {
            str(house): {'time': self.times.get(house, 0), 'kibo': [asdict(k) for k in kibo]}
            for house, kibo in sorted(self.houses.items())}})

    @property
    def kibo(self) -> List[BoxKibo]:
        return [kibo for _, house in sorted(self.houses.items()) for kibo in house]

    def at(self, house, row, col):
        return next((k for k in self.houses.get(house, ()) if (k.row, k.col) == (row, col)), None)

    def house_set(self, house: int, kibo: Iterable[BoxKibo], now=None):
        """The kibo of a house just looked through; one read the same as before counts one read more"""
        out = []
        for new in kibo:
            old = self.at(house, new.row, new.col)
            if old is not None and old is not new and old.same_read(new):
                new.reads = old.reads + 1
            out.append(new)
        self.houses[house] = out
        self.times[house] = int(time.time() if now is None else now)

    def due(self, houses: Sequence[int], days: float, now=None) -> List[int]:
        """Houses not looked through for `days`, the longest ago first"""
        now = time.time() if now is None else now
        late = [h for h in houses if now - self.times.get(h, 0) >= days * 86400]
        return sorted(late, key=lambda h: (self.times.get(h, 0), h))

    def judge(self, keep: int = 1):
        """Verdict of every kibo from all that was read; the ones characters carry are the ones partners are for"""
        records = [(kibo, kibo.kibo_record()) for kibo in self.kibo]
        context = ValueContext.of([r for _, r in records], used=[r for k, r in records if k.used], keep=keep)
        for kibo, record in records:
            value = judge(record, context)
            kibo.verdict, kibo.reasons = value.verdict, list(value.reasons)

    def best(self, count: int = 20) -> List[BoxKibo]:
        """The kibo worth the player's attention, the best kinds first"""
        rows = [k for k in self.kibo if k.verdict in REPORT_VERDICTS]
        rows.sort(key=lambda k: (REPORT_VERDICTS.index(k.verdict), -max(map(grade_rank, k.stats.values()), default=0),
                                 -len(k.reasons), k.slot))
        return rows[:count]
