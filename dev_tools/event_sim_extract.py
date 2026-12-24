"""
Data of the training sims among the events (花会缘结之约, 刃鸣！狩猎盛典！) from the game tables into
assets/event/sim/<event id>.json, one file for each row of game_events_cul. tasks/event/sim plays any of them from its
file, a new sim needs this run and nothing else.

    python -m dev_tools.event_sim_extract --data /path/to/AzurPromiliaData       # the root with CN/tables and JP/tables
    python -m dev_tools.event_sim_extract --data ... --check

What the columns mean is written at the fields below; what the game makes of them (training gain, odds of a check, the
final score) is in tasks/event/sim/policy.py, each with the run it was read from.
"""
import argparse
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FOLDER = 'assets/event/sim'
# Map where the quest of an event starts, both in 弗利斯. No table names it, an event without one is not opened early
MAPS = {60001: 101, 60002: 101}
# Guides of the first visits, the groups of guide_words (id // 100). No table links them to their event
GUIDES = {60001: (30138, 30148), 60002: (50001, 50015)}
# Those that want something bought with the money of the run, and the page of the run they stand on: a snack on the
# first outing, the voucher for a hunt, a desk on instalment
GUIDE_BUYS = {5000313: 'shop', 5001207: 'guild', 5001309: 'shop'}
# Of these, text only: behavior_guide_50013 describes there and waits for no button
GUIDE_BUYS_TEXT = (5001309,)
PREFIX = 'game_events_cul'
# One row of a dict per line: a diff of an update shows what changed
LINES = ('events', 'options', 'effects', 'status', 'assists', 'goods', 'trials', 'starts', 'ends', 'missions', 'guides')


class Tables:
    def __init__(self, folder):
        self.folder = folder

    def load(self, name, region='CN', key=None):
        """
        Returns:
            list[dict] | dict[int, dict]: Rows, text columns resolved; by their key if one is given
        """
        with open(os.path.join(self.folder, region, 'tables', f'{name}.json'), encoding='utf-8') as f:
            data = json.load(f)
        texts = next(iter((data.get('texts') or {}).values()), {})
        columns = [c['name'] for c in data['columns'] if c.get('text')]
        for row in data['rows']:
            for column in columns:
                if row.get(column):
                    row[column] = texts.get(str(row[column]), row[column])
        if key is None:
            return data['rows']
        return {row[key]: row for row in data['rows']}

    def names(self, name, key, column):
        """
        Returns:
            dict[int, dict[str, str]]: Key -> the column's text as {'cn': ..., 'jp': ...}
        """
        cn, jp = (self.load(name, region, key) for region in ('CN', 'JP'))
        return {ident: {'cn': clean(row[column]), 'jp': clean(jp[ident][column]) if ident in jp else ''}
                for ident, row in cn.items()}

    def version(self):
        out = []
        for region in ('CN', 'JP'):
            with open(os.path.join(self.folder, region, 'version.json'), encoding='utf-8') as f:
                out.append(json.load(f))
        return out


def clean(text):
    return re.sub(r'<[^>]*>', '', str(text or '')).replace('\n', ' ').strip()


def ints(text, sep='|'):
    return [int(x) for x in str(text or '').split(sep) if x.lstrip('-').isdigit()]


def pairs(text):
    """'101#15|102#2' -> [[101, 15], [102, 2]]"""
    return [ints(part, '#') for part in str(text or '').split('|') if part and part != '0']


class Sim:
    def __init__(self, tables, row):
        self.t = tables
        self.row = row
        self.id = row['Id']

    def rows(self, name, column='systemId'):
        return [r for r in self.t.load(f'{PREFIX}_{name}') if r[column] == self.id]

    def text(self, name, key, column, ident):
        cache = self.t.__dict__.setdefault('cache', {})
        if (name, column) not in cache:
            cache[name, column] = self.t.names(f'{PREFIX}_{name}', key, column)
        return cache[name, column].get(ident, {'cn': '', 'jp': ''})

    def run(self):
        """The rules of a run"""
        row = self.row
        names = self.t.names('game_events', 'id', 'name')
        return {
            'id': self.id,
            'name': names.get(self.id, {'cn': '', 'jp': ''}),
            'map': MAPS.get(self.id, 0),
            'days': [row['trainingDayNum1'], row['trainingDayNum2'], row['trainingDayNum3']],
            'actions': row['actionCount'],
            'outings': row['expeditionCount'],
            'stamina': [row['defaultStamina'], row['maxStamina']],
            'mood': row['defaultMood'],
            # What a failed / a very good training brings, 1.0 the normal one
            'modifiers': [row['failModifier'] / 10000, row['greatSuccessModifier'] / 10000],
            'dice': row['diceamount'],
            # Endings that open the endless trial, and the runs the archive holds
            'endless': row['endless'],
            'archive': row['maxArchiveCount'],
            'attrs': [{'id': r['AttrId'], **self.text('attr', 'AttrId', 'name', r['AttrId'])}
                      for r in self.rows('attr')],
            # Attribute needed, bonus on a check, factor of the attribute in the score, letter
            'rates': [[r['needAttr'] or 0, r['ACBonus'] or 0, r['finalscore'] / 10000, r['ratingText']]
                      for r in self.rows('attrRate', 'eventid')],
            # Sum of the attributes needed, factor of the score
            'ranks': [[r['needTotalAttr'] or 0, r['coefficient'] / 10000] for r in self.rows('rank', 'systemid')],
            'moods': [r['moodModifier'] / 10000 for r in self.rows('mood')],
        }

    def trains(self):
        """Each training by level: exp needed, attributes, stamina, money, exp it gives"""
        out = {}
        for r in self.rows('train'):
            out.setdefault(r['trainOption'], []).append({
                'exp': r['needEXP'] or 0, 'gain': pairs(r['addTrainAttr']), 'stamina': r['costStamina'],
                'money': r.get('cost') or 0, 'gives': r['addEXP'] or 0, 'bond': r['addBond'] or 0,
                'bond_kibo': (ints(r['addBondkibo']) or [0])[-1]})
        return out

    def rests(self):
        return [{'weight': r['weight'] or 0, 'type': r['type'], 'stamina': r['addStamina'], 'money': r.get('earn') or 0,
                 'effects': ints(r['effect'])} for r in self.rows('rest')]

    def assists(self):
        out = {}
        levels = {}
        for r in self.t.load(f'{PREFIX}_assistlevel'):
            levels.setdefault(r['assisId'], []).append(r)
        for r in self.rows('assist'):
            rows = sorted(levels.get(r['assistId'], []), key=lambda x: x['bondLevel'] or 0)
            if not rows:
                continue
            out[r['assistId']] = {
                'name': self.text('assistlevel', 'Id', 'name', rows[0]['Id']),
                'kibo': r['assisttype'] == 2,
                # 1: opened by its row of the cultivation between the runs, not by an ending
                'rule': r['unlockrule'] or 0,
                'levels': [{
                    'need': x['needPoints'] or 0, 'weights': pairs(x['assistTrainWeight']),
                    'gain': (x['assistTrainModifier'] or 0) / 10000, 'add': pairs(x['assistTrainAdd']),
                    'bond_odds': (x['bondTrainProbability'] or 0) / 10000,
                    'bond_gain': (x['bondTrainModifier'] or 10000) / 10000,
                    'mood': (x['assistmoodModifieradd'] or 0) / 10000,
                    'stamina': (x['assistStaminacost'] or 10000) / 10000,
                    'score': x['finalscore'] or 0, 'effects': ints(x['lvlupeffect']),
                } for x in rows]}
        return out

    def starts(self):
        out = {}
        for r in self.rows('starting'):
            out[f"{r['startingId']}{'h' if r['difficult'] else ''}"] = {
                'start': r['startingId'], 'hard': bool(r['difficult']),
                'name': self.text('starting', 'id', 'startingName', r['id']),
                'day': r['unlockTime'] or 0, 'needs': self.needs(r['condition']),
                'assists': ints(r['initialCharacter']), 'extra': r['exCharAmonut'] or 0,
                'locked': ints(r['lockCharacter']), 'effects': ints(r['effect'])}
        return out

    @staticmethod
    def needs(text):
        """80004#event#start: that direction finished; 80003#event#n: n endings; 80009#event#attr#grade"""
        out = {}
        for part in pairs(text):
            if part[0] == 80004:
                out['start'] = part[2]
            elif part[0] == 80003:
                out['endings'] = part[2]
            elif part[0] == 80009:
                out['attr'], out['grade'] = part[2], part[3]
        return out

    def ends(self):
        return {r['endingId']: {
            'name': self.text('end', 'endingId', 'endingName', r['endingId']),
            'day': r['unlockTime'] or 0, 'needs': self.needs(r['condition']),
            'trials': pairs(r['trial'])} for r in self.rows('end')}

    def trials(self):
        return {r['trialId']: {
            'name': self.text('trial', 'trialId', 'trialName', r['trialId']),
            'phase': r['phase'], 'hard': bool(r['difficult']), 'starts': ints(r['staring']), 'ending': r['ending'] or 0,
            'rank': r['rankLevel'] or 0, 'goals': ints(r['goal']), 'score': ints(r['finalscore']),
            'dungeon': r['dungeonId'],
            # By stars: 1, 2, 3
            'effects': [ints(part, '#') for part in str(r['effect1'] or '').split('|') if part]}
            for r in self.rows('trial')}

    def status(self):
        return {r['statusID']: {
            'name': self.text('status', 'statusID', 'statusName', r['statusID']),
            'bad': bool(r['isNegative']), 'days': r['duration'] or 0, 'charge': r['charge'] or 0,
            'effects': ints(r['effect'])} for r in self.rows('status', 'activityid')}

    def events(self):
        """
        Returns:
            tuple[dict, dict]: Events, the options a choice is made between on their way; options, each with the step
                it leads to: the next one with a choice, 0 if there is none
        """
        steps = {}
        for r in self.t.load(f'{PREFIX}_eventstep'):
            steps.setdefault(r['systemId'], {})[r['step']] = r
        table = self.t.load(f'{PREFIX}_eventoption', key='optionId')
        events, options = {}, {}
        for r in self.rows('event'):
            own = steps.get(r['id'], {})

            def choice(step):
                """The step with the next choice from here on"""
                seen = set()
                while step in own and step not in seen:
                    seen.add(step)
                    if own[step]['option']:
                        return step
                    step = own[step]['nextStep']
                return 0

            first = [s for s, x in own.items() if x['isFirstStep']]
            choices, start = {}, 0
            for step, x in own.items():
                picks = [i for i in ints(x['option']) if i in table and table[i]['optionId'] != 999]
                if not picks:
                    continue
                if step in first:
                    # 进入事件 and 离开 of the card
                    start = choice(table[picks[0]]['nextStep'])
                    continue
                choices[step] = picks
                for i in picks:
                    o = table[i]
                    options[i] = {
                        'name': self.text('eventoption', 'optionId', 'optionName', i),
                        'desc': self.text('eventoption', 'optionId', 'optionDesc', i),
                        'weight': o['weight'] or 0, 'order': o['option'] or 0, 'cond': o['unlockCondition'] or '',
                        'effects': ints(str(o['effect'] or '').replace('#', '|')), 'next': choice(o['nextStep']),
                        'check': [o['checkType'] or 0, o['checkDifficulty'] or 0, o['checklevel'] or 0],
                        'fail': ints(str(o['effectFail'] or '').replace('#', '|')),
                        'fail_next': choice(o['nextStepFail'])}
            events[r['id']] = {
                'name': self.text('event', 'id', 'eventName', r['id']), 'type': r['eventType'],
                'weight': r['randweight'] or 0, 'days': r['duration'] or 0, 'repeat': r['repeattime'] or 0,
                'cond': r['unlockCondition'] or '', 'start': start, 'choices': choices}
        return events, options

    def labels(self):
        """The words below the events on the outing map"""
        rows = [self.text('event', 'id', 'iconName', r['id']) for r in self.rows('event')]
        return sorted({name for row in rows for name in row.values() if name})

    def goods_gives(self, desc):
        """
        The table of goods has no column for what they do, only the text: 专注+45，修行时获得属性+5%，尤尼消耗+10%。

        Returns:
            dict: 'gives' in the form of the effects [kind, [[...], ...]], 'for' the days and 'charge' the trainings it
                lasts, 'train' [attribute, points, stamina, money] of what is put up for one training. Empty for what
                is not known here, nobody buys that
        """
        text = re.sub(r'<[^>]*>', '', desc)
        attrs = {row['name']: row['AttrId'] for row in self.rows('attr')}
        out, gives = {}, []
        if m := re.search(r'效果持续(\d+)天', text):
            out['for'] = int(m[1])
        if m := re.search(r'下(\d+)次修行时', text):
            out['charge'] = int(m[1])
        if m := re.search(r'(\w+)修行时所有属性额外\+(\d+)，专注消耗\+(\d+)，尤尼消耗\+(\d+)', text):
            if m[1] in attrs:
                out['train'] = [attrs[m[1]], int(m[2]), int(m[3]), int(m[4])]
            return out
        for name, ident in attrs.items():
            if m := re.search(rf'{name}\+(\d+)(?!%)', text):
                gives.append([3, [[ident, int(m[1])]]])
        if m := re.search(r'所有属性\+(\d+)、\+(\d+)或\+(\d+)', text):
            mean = round(sum(int(v) for v in m.groups()) / 3)
            gives.append([3, [[ident, mean] for ident in attrs.values()]])
        if '增幅为' in text or '随机获得：' in text and not gives:
            return out
        for kind, pattern in ((1, r'专注\+(\d+)'), (5, r'心情\+(\d+)'), (16, r'检定结果\+(\d+)')):
            if m := re.search(pattern + r'(?!%)', text):
                gives.append([kind, [[int(m[1])]]])
        if m := re.search(r'修行时，?获得属性(?:额外)?\+(\d+)%', text):
            gives.append([15, [[ident, int(m[1]) * 100] for ident in attrs.values()]])
        for kind, word in ((24, '专注消耗'), (37, '尤尼消耗')):
            if m := re.search(word + r'([+-]\d+)%', text):
                gives.append([kind, [[10000 + int(m[1]) * 100]]])
            elif f'修行时不再消耗{word[:2]}' in text:
                gives.append([kind, [[0]]])
        for kind, pattern in ((25, r'情谊值获取\+(\d+)%'), (26, r'游历时获得属性\+(\d+)%'),
                              (27, r'专注回复效果\+(\d+)%'), (38, r'游历时获得尤尼\+(\d+)%')):
            if m := re.search(pattern, text):
                gives.append([kind, [[int(m[1]) * 100]]])
        if m := re.search(r'可解锁游历事件：(\S+?)。', text):
            found = [r['id'] for r in self.rows('event') if r['eventName'] == m[1]]
            gives += [[29, [[i]]] for i in found[:1]]
        if gives:
            out['gives'] = gives
        return out

    def goods(self):
        """What the shops inside a run sell"""
        return {r['id']: {
            **self.goods_gives(r['desc'] or ''),
            'name': self.text('shop', 'id', 'name', r['id']), 'desc': self.text('shop', 'id', 'desc', r['id']),
            'shop': r['type'], 'kind': r['goodstype'], 'cost': r['cost'] or 0, 'debt': pairs(r['debt']),
            'starts': ints(r['staringId']), 'order': r['order'] or 0, 'last': r['latesttime'] or 0,
            'days': r['duration'] or 0} for r in self.rows('shop')}

    def slots(self):
        """
        Returns:
            list[int]: Most articles in each tab of the shop, the hunt vouchers have a page of their own
        """
        return [r['maxcount'] for r in sorted(self.rows('shoptype'), key=lambda r: r['id']) if r['type'] == 1]

    def kinds(self):
        return {r['id']: {'day': r['limitbyday'] or 0, 'all': r['limitbyall'] or 0} for r in self.rows('goodstype')}

    def triggers(self):
        """Effects of a day of the run or by chance: [timing (type|1|day ...), odds, [[weight, effects], ...]]"""
        timing = {r['triggertimingid']: r for r in self.rows('commontrigger')}
        out = {}
        for r in self.rows('commoneffect'):
            for i in ints(r['triggertimingid']):
                t = timing[i]
                out.setdefault(i, [ints(t['triggertiming']), t['triggerchance'] / 10000, []])[2].append(
                    [r['weight'] or 0, ints(r['triggereffect'])])
        return list(out.values())

    def missions(self):
        out = {}
        for r in self.t.load('game_events_reward'):
            if r['groupId'] == self.id:
                out[r['id']] = {'finish': r['finishCondition'], 'reward': pairs(r['rewardShow'] or r['reward'])}
        return out

    def guides(self):
        """
        Returns:
            dict: Text of each step as a phone shows it, the page it buys something on, and if that is only said
        """
        first, last = GUIDES.get(self.id, (0, -1))
        rows = self.t.names('guide_words', 'id', 'mWords')
        return {ident: {'name': name, 'buys': GUIDE_BUYS.get(ident, ''),
                        **({'text': True} if ident in GUIDE_BUYS_TEXT else {})}
                for ident, name in sorted(rows.items()) if first <= ident // 100 <= last and name['cn']}

    def growth(self):
        """
        Returns:
            int: Lowest price of a level of what the runs leave behind (邂逅, 良友)
        """
        prices = [pairs(r['cost'])[0][-1] for r in self.t.load(f'{PREFIX}_excultivation')
                  if r['eventsid'] == self.id and r['lvl'] and r['cost']]
        return min(prices, default=0)

    def data(self):
        out = self.run()
        out['growth'] = self.growth()
        out['trains'] = self.trains()
        out['rests'] = self.rests()
        out['triggers'] = self.triggers()
        out['starts'] = self.starts()
        out['ends'] = self.ends()
        out['trials'] = self.trials()
        out['assists'] = self.assists()
        out['status'] = self.status()
        out['events'], out['options'] = self.events()
        out['labels'] = self.labels()
        out['kinds'] = self.kinds()
        out['slots'] = self.slots()
        out['goods'] = self.goods()
        out['missions'] = self.missions()
        out['guides'] = self.guides()
        # The effects anything above names
        table = self.t.load(f'{PREFIX}_effect', key='Id')
        used, todo = {}, self.effect_ids(out)
        while todo:
            ident = todo.pop()
            if ident in used or ident not in table:
                continue
            kind, param = table[ident]['type'], str(table[ident]['param'] or '')
            used[ident] = [kind, [ints(p, '#') for p in param.split('|') if p]]
            if kind in (30, 31, 50):
                todo += [i for part in used[ident][1] for i in part]
        out['effects'] = {k: used[k] for k in sorted(used)}
        return out

    @classmethod
    def effect_ids(cls, node):
        out = []
        if isinstance(node, dict):
            for key, value in node.items():
                if key in ('effects', 'fail'):
                    out += [i for v in value for i in (v if isinstance(v, list) else [v])]
                else:
                    out += cls.effect_ids(value)
        elif isinstance(node, list):
            for value in node:
                out += cls.effect_ids(value)
        return out


def dump(data, version):
    lines = ['{', f' "source": {json.dumps(version, ensure_ascii=False)},']
    items = list(data.items())
    for i, (key, value) in enumerate(items):
        end = ',' if i < len(items) - 1 else ''
        if key in LINES:
            rows = [f'  {json.dumps(str(k))}: {json.dumps(v, ensure_ascii=False)}' for k, v in value.items()]
            lines.append(f' "{key}": {{\n' + ',\n'.join(rows) + f'\n }}{end}' if rows else f' "{key}": {{}}{end}')
        else:
            lines.append(f' "{key}": {json.dumps(value, ensure_ascii=False)}{end}')
    return '\n'.join(lines + ['}', ''])


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--data', required=True)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    tables = Tables(args.data)
    version = [f"{v['region']} {v['client_version']} {v['resource_versions']['default_package']}"
               for v in tables.version()]
    outdated = False
    for row in tables.load(PREFIX):
        path = os.path.join(ROOT, FOLDER, f"{row['Id']}.json")
        text = dump(Sim(tables, row).data(), version)
        old = open(path, encoding='utf-8').read() if os.path.exists(path) else ''
        if old == text:
            continue
        outdated = True
        if args.check:
            print(f'outdated: {path}')
            continue
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8', newline='\n') as f:
            f.write(text)
        print(f'written: {path} {len(text) // 1024} kB')
    return int(args.check and outdated)


if __name__ == '__main__':
    sys.exit(main())
