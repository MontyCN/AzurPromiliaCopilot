from module.base.words import has_any_word, has_word, variants, word_pattern


def test_variants_cn_first():
    assert variants('购买') == ('购买', '購入')
    assert variants('不存在的词') == ('不存在的词',)


def test_has_word_either_language():
    assert has_word('每周限购:1/1', '限购')
    assert has_word('購入', '购买')
    assert has_word('购买', '购买')
    assert not has_word('確定', '购买')
    assert has_any_word('建設', '购买', '建造')


def test_word_pattern():
    import re
    assert re.search(word_pattern('购买'), '商品を購入する')


def test_toast_words_of_home():
    # hatch collection refused (#58): 奇波小屋已满或已上锁，无法领取
    jp = 'キボ小屋が満員、またはロックされているため受け取れません。'
    assert has_word(jp, '无法领取') and has_word(jp, '已满') and has_word(jp, '上锁')
    assert has_word('奇波小屋已满或已上锁，无法领取', '无法领取')
    # the particle cap dialog of a collect (#54), 微粒子 holds 微粒 and 上限 is the same in JP
    assert has_any_word('一部の元素の微粒子の貯蔵上限に達しています。', '微粒', '上限')


def test_words_with_a_key_below_zero():
    # Not in the decoded tables before 12-24
    assert has_word('派遣待ち', '待派驻奇波') and has_word('編成中', '编队中')
    assert has_word('ログイン', '登录') and not has_word('ログアウト', '登录')


def test_old_kanji_forms_of_the_ocr():
    # read live from jp_release_mode.webp: 農園內 and 出擊中 on some pills, 農園内 on others
    assert has_word('農園內', '家园中') and has_word('農園内', '家园中')
    assert has_word('出擊中', '出战中')
    assert not has_word('出擊中', '家园中')
