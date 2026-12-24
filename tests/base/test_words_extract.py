from dev_tools.words_extract import merge, words_of


def test_words_by_title():
    table = {'rows': [{'title': 'ui_login', 'words': '-81'}, {'title': 'ui_gone', 'words': '7'}],
             'texts': {'zh-CN': {'-81': '登录'}}}
    assert words_of(table, 'zh-CN') == {'ui_login': '登录'}


def test_what_the_file_has_stays():
    words = {'角色': ['キャラクター'], '售罄': ['売切'], '已满': ['満員']}
    cn = {'a': '角色', 'b': '售罄', 'c': '登录', 'd': '特殊', 'e': '奇波', 'f': '角色'}
    jp = {'a': 'キャラ', 'b': '売り切れ', 'c': 'ログイン', 'd': '特殊', 'f': '役者'}
    assert merge(words, cn, jp) == {
        # キャラ is a part of キャラクター
        '角色': ['キャラクター', '役者'],
        '售罄': ['売切', '売り切れ'],
        '已满': ['満員'],
        # the same text in both languages and a title the JP client does not have are left out
        '登录': ['ログイン'],
    }
    assert words == {'角色': ['キャラクター'], '售罄': ['売切'], '已满': ['満員']}
