from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from tasks.redeem.codes import (
    CODE_FORMAT, EXPIRED, INELIGIBLE, INVALID, REDEEMED, TOO_FAST, USED, drop_mistyped, parse_codes, parse_record,
    record_line, result_match, same_code)
from tasks.redeem.public import PUBLIC_CODES, UTC_OFFSET, PublicCode, public_codes


def test_parse_codes():
    text = '\n'.join([
        'LSXY520',
        '  LSXYFULI , LSXYGONGCE',
        '# a comment line',
        '',
        'LSXY520',
        'lsxy520',
    ])
    assert parse_codes(text) == ['LSXY520', 'LSXYFULI', 'LSXYGONGCE', 'lsxy520']
    assert parse_codes('') == []


def test_record():
    line = record_line('LSXY520', REDEEMED)
    assert line.startswith('LSXY520 兑换成功 20')
    assert parse_record('\n'.join([line, 'APCTEST 兑换码不存在 2026-12-02', ''])) == {'LSXY520', 'APCTEST'}


def test_result_match():
    # Seen on the device, OCR turns the full-width comma into a half-width one
    assert result_match('兑换成功,请前往邮件查看奖励') is REDEEMED
    assert result_match('兑换码不存在') is INVALID
    assert result_match('兑换码已超过可兑换次数') is USED
    # From the text table of the game
    assert result_match('兑换成功！已将物品发送至邮箱。') is REDEEMED
    assert result_match('兑换失败！兑换码无效。') is INVALID
    assert result_match('兑换码已被使用') is USED
    assert result_match('不符合兑换码使用条件') is INELIGIBLE
    assert result_match('兑换码已过期') is EXPIRED
    assert result_match('点击过快，请稍后尝试') is TOO_FAST
    assert result_match('兑换失败！兑换码可兑换数量为零。') is USED
    assert result_match('兑换码已失效') is EXPIRED
    assert result_match('引き換えコードの交換回数が上限に達しました。') is USED
    # The JP texts of the same rows
    assert result_match('引き換えが完了しました。メールで報酬を確認してください。') is REDEEMED
    assert result_match('交換に成功しました！アイテムはメールボックスに送付済みです。') is REDEEMED
    assert result_match('引き換えコードが存在しません。') is INVALID
    assert result_match('交換に失敗しました。無効なコードです。') is INVALID
    assert result_match('この引き換えコードは無効です。') is EXPIRED
    assert result_match('この引き換えコードは使用済みです。') is USED
    assert result_match('交換に失敗しました。残り交換可能回数がゼロです。') is USED
    assert result_match('引き換えコードの使用条件を満たしていません。') is INELIGIBLE
    assert result_match('操作の間隔が短すぎるため、しばらくしてからもう一度お試しください。') is TOO_FAST
    assert not TOO_FAST.final
    assert result_match('请输入兑换码') is None
    assert result_match('引き換えコードを入力してください。') is None


CN = timezone(timedelta(hours=8))


def test_public_codes_end():
    code = PublicCode('A1', 'cn', '2026-12-31 23:59', '', 'x')
    assert not code.expired(datetime(2026, 12, 31, 23, 59, 30, tzinfo=CN))
    assert code.expired(datetime(2027, 1, 1, 0, 0, tzinfo=CN))
    # A JP time is Japan time, an hour before the same clock in China
    code = PublicCode('A1', 'jp', '2026-12-31 23:59', '', 'x')
    assert code.expired(datetime(2026, 12, 31, 23, 30, tzinfo=CN))
    assert not PublicCode('A1', 'cn', '', '', 'x').expired(datetime(2030, 1, 1, tzinfo=CN))


def test_public_codes_list():
    codes = [c.code for c in PUBLIC_CODES]
    assert len(set(codes)) == len(codes)
    for code in PUBLIC_CODES:
        assert CODE_FORMAT.match(code.code) and code.source and code.lang in UTC_OFFSET
    now = datetime(2026, 12, 22, tzinfo=CN)
    assert 'LSXY520' in public_codes('cn', now)
    assert not set(public_codes('jp', now)) & set(public_codes('cn', now))
    # Only what has no published end is left
    late = public_codes('cn', datetime(2028, 1, 1, tzinfo=CN))
    assert late == [c.code for c in PUBLIC_CODES if c.lang == 'cn' and not c.until]


def test_pending(monkeypatch):
    import tasks.redeem.redeem as mod
    monkeypatch.setattr(mod, 'public_codes', lambda lang, now: ['PUB1', 'OWN1', 'PUB2'])
    conf = SimpleNamespace(PublicCodes=True, Codes='OWN1\nOWN2',
                           Record='OWN2 兑换码已过期 2026-12-01\nPUB1 兑换成功 2026-12-02')
    task = mod.Redeem.__new__(mod.Redeem)
    task.config = SimpleNamespace(Redeem=conf)
    # The player's own first, nothing of the record again, whatever its result was
    assert task.redeem_pending() == ['OWN1', 'PUB2']
    conf.PublicCodes = False
    assert task.redeem_pending() == ['OWN1']


def test_unknown_answer_is_recorded_once(monkeypatch):
    import tasks.redeem.redeem as mod
    task = mod.Redeem.__new__(mod.Redeem)
    sent = []
    task.redeem_input = lambda code: sent.append(code) or True
    task.redeem_submit = lambda: '活动 尚未开始'
    result = task.redeem_code('PUB1')
    assert sent == ['PUB1'] and result.final
    assert parse_record(record_line('PUB1', result)) == {'PUB1'}
    assert '活动尚未开始' in record_line('PUB1', result)


def test_result_match_jp():
    # notice_option_cdk*, ui_cdkey_* of the JP client. A failure says 交換 too
    assert result_match('交換に成功しました！アイテムはメールボックスに送付済みです。') is REDEEMED
    assert result_match('交換に失敗しました。無効なコードです。') is INVALID
    assert result_match('この引き換えコードは使用済みです。') is USED
    assert result_match('引き換えコードの使用条件を満たしていません。') is INELIGIBLE
    assert result_match('操作の間隔が短すぎるため、しばらくしてからもう一度お試しください。') is TOO_FAST


def test_code_never_typed_is_not_submitted():
    import tasks.redeem.redeem as mod
    task = mod.Redeem.__new__(mod.Redeem)
    task.redeem_input = lambda code: False
    task.redeem_submit = lambda: pytest.fail('submitted a wrong text')
    assert task.redeem_code('PUB1') is None


def test_same_code():
    assert same_code('LSXY520', 'LSXY520')
    # Look-alikes of the font, the cursor
    assert same_code('LSXYFULl', 'LSXYFULI') and same_code('LSXYFULI|', 'LSXYFULI')
    # What stayed in the field on the cloud client
    assert not same_code('aLSXYFULI', 'LSXYFULI')
    assert not same_code('', 'LSXYFULI') and not same_code('LSXYFUL', 'LSXYFULI')


def test_mistyped_codes_are_tried_again_once():
    import tasks.redeem.redeem as mod
    record = 'LSXYFULI 兑换码不存在 2026-12-05\nLSXY520 兑换成功 2026-12-02\nOLD 兑换码已过期 2026-12-02'
    assert drop_mistyped(record) == ('LSXY520 兑换成功 2026-12-02\nOLD 兑换码已过期 2026-12-02', ['LSXYFULI'])
    assert drop_mistyped('') == ('', [])

    task = mod.Redeem.__new__(mod.Redeem)
    task.config = SimpleNamespace(Redeem=SimpleNamespace(Record=record, RecordChecked=False))
    # The Android client typed them right
    task.device = SimpleNamespace()
    task.redeem_record_check()
    assert task.config.Redeem.Record == record and not task.config.Redeem.RecordChecked
    task.device = SimpleNamespace(is_cloud_web=True)
    task.redeem_record_check()
    assert 'LSXYFULI' not in task.config.Redeem.Record and task.config.Redeem.RecordChecked
    # What the fixed version writes stays
    task.config.Redeem.Record = record
    task.redeem_record_check()
    assert task.config.Redeem.Record == record
