import re

from alasio.base.timer import getnow

# What `adb shell input text` can type as it is, gift codes are letters and digits
CODE_FORMAT = re.compile(r'^[A-Za-z0-9_-]{1,40}$')


class RedeemResult:
    """
    A message of the result dialog, the record keeps its short text
    """

    def __init__(self, name, text, keywords, final=True):
        """
        Args:
            name (str): Result name in logs
            text (str): Short form of the message, written into the record
            keywords (tuple[str]): The message on screen contains one of them
            final (bool): False if the code should be tried again
        """
        self.name = name
        self.text = text
        self.keywords = keywords
        self.final = final

    def __str__(self):
        return self.name

    __repr__ = __str__


# Messages of the result dialog. Seen on the CN client:
#   兑换成功，请前往邮件查看奖励
#   兑换码不存在
#   兑换码已超过可兑换次数 (redeemed on this account already)
# Others from the text table of the game (words: notice_option_cdk*, ui_cdkey_*):
#   兑换成功！已将物品发送至邮箱。 / 兑换失败！兑换码无效。 / 兑换失败！兑换码可兑换数量为零。 / 兑换码已被使用
#   兑换码已失效 / 不符合兑换码使用条件 / 点击过快，请稍后尝试
# The JP client has the same rows. Seen on it: 引き換えコードの交換回数が上限に達しました
REDEEMED = RedeemResult('redeemed', '兑换成功', ('兑换成功', '交換に成功', '引き換えが完了'))
INVALID = RedeemResult('invalid', '兑换码不存在', ('不存在', '无效', '存在しません', '無効'))
USED = RedeemResult('used', '兑换码已超过可兑换次数', (
    '可兑换次数', '可兑换数量', '已被使用', '已兑换', '使用済み', '交換回数が上限', '交換可能回数'))
EXPIRED = RedeemResult('expired', '兑换码已过期', ('过期', '已失效', 'コードは無効'))
INELIGIBLE = RedeemResult('ineligible', '不符合兑换码使用条件', ('使用条件',))
TOO_FAST = RedeemResult('too_fast', '点击过快', ('点击过快', '稍后尝试', '間隔が短'), final=False)
# この引き換えコードは無効です is 兑换码已失效, 無効なコードです is 兑换码无效: expired before invalid
RESULTS = (REDEEMED, EXPIRED, INVALID, USED, INELIGIBLE, TOO_FAST)


# Characters the font of the field does not tell apart, or the OCR mixes up
LOOKALIKE = str.maketrans({'0': 'o', '1': 'l', 'i': 'l', '|': 'l', '5': 's', '8': 'b', '2': 'z', '_': '-'})


def same_code(text, code):
    """
    Args:
        text (str): OCR result of the field
        code (str): Code typed into it

    Returns:
        bool: If the field holds the code, look-alike characters taken as the same
    """
    def plain(value):
        return ''.join(value.split()).lower().translate(LOOKALIKE)

    # The blinking cursor behind the text reads as |
    return plain(code) in (plain(text), plain(text.rstrip().removesuffix('|')))


def result_match(text):
    """
    Args:
        text (str): OCR result of the message

    Returns:
        RedeemResult | None:
    """
    for result in RESULTS:
        if any(keyword in text for keyword in result.keywords):
            return result
    return None


def unknown_result(message):
    """
    Args:
        message (str): A message none of RESULTS knows

    Returns:
        RedeemResult: Final, its record text is the message itself
    """
    return RedeemResult('unknown', message.replace(' ', '')[:40], ())


def parse_codes(text):
    """
    Args:
        text (str): Codes the user typed, one per line. Spaces and commas separate codes too,
            a line starting with # is a comment

    Returns:
        list[str]: Codes in their order, duplicates dropped. Codes are case-sensitive.
    """
    codes = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        for code in re.split(r'[\s,，;；、]+', line):
            if code and code not in codes:
                codes.append(code)
    return codes


def parse_record(text):
    """
    Args:
        text (str): The record, one line per code tried: "<code> <result> <date>"

    Returns:
        set[str]: Codes in the record
    """
    codes = set()
    for line in text.splitlines():
        parts = line.split()
        if parts:
            codes.add(parts[0])
    return codes


def drop_mistyped(text):
    """
    Up to 0.4.13 the cloud client typed an "a" in front of every code, the game said 兑换码不存在 and the code was never
    tried again. A line does not tell which version wrote it, so all of them are dropped, once per config: a code that
    really does not exist is back after one more try.

    Args:
        text (str): The record

    Returns:
        tuple[str, list[str]]: The record without the codes that do not exist, and those codes
    """
    kept, dropped = [], []
    for line in text.splitlines():
        if result_match(line) is INVALID:
            dropped.append(line.split()[0])
        else:
            kept.append(line)
    return '\n'.join(kept), dropped


def record_line(code, result):
    """
    Args:
        code (str):
        result (RedeemResult):

    Returns:
        str: e.g. "LSXY520 兑换成功 2026-12-02"
    """
    return f'{code} {result.text} {getnow().strftime("%Y-%m-%d")}'
