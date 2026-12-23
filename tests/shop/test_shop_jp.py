from tasks.shop.ui import parse_limit, parse_price, shop_cn


def test_limit_lines_in_jp():
    assert parse_limit('今期の購入制限：3/3') == ('monthly', 3)
    assert parse_limit('購入制限（通算）：1/1') == ('permanent', 1)
    # as it comes from the OCR: the brackets are half-width then (日渡尘影, JP 12-23)
    assert parse_limit('購入制限(通算):1/1') == ('permanent', 1)
    assert parse_limit('今週の購入制限：1/2') == ('weekly', 1)
    assert parse_limit('毎月購入制限：2/2') == ('monthly', 2)
    assert parse_limit('本日の購入制限：4') == ('daily', 4)
    assert parse_limit('通算購入制限：2') == ('permanent', 2)
    # the cards of 闪亮奇珍 count down what is left this week (JP 12-18)
    assert parse_limit('今週残り:20') == ('weekly', 20)
    assert parse_limit('週残り:10') == ('weekly', 10)
    # the CN lines are read as before
    assert parse_limit('本周限购:1/1') == ('weekly', 1)


def test_prices_and_words_in_jp():
    assert parse_price('無料') == 0
    assert parse_price('2.5万') == 25000
    assert '解锁' in shop_cn('レベル50で解放') and '售罄' in shop_cn('売り切れ')
