"""
Add the words of a client version to module/base/words_jp.json: the texts of the `words` table of the two clients with
the same title, CN -> JP (module/base/words.py reads them).

What the file has stays, in its order: words read off the JP screens are in it that no table has. A pair the two
clients write the same way is left out, and so is another JP text of a word that is only a part of one it has
(キャラ beside キャラクター: has_word would find it in too much).

    python -m dev_tools.words_extract --data /path/to/AzurPromiliaData
    python -m dev_tools.words_extract --data ... --check      # exit 1 if words are missing
"""
import argparse
import json
import os
import sys

from dev_tools.affinity_extract import load, texts

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUTPUT = 'module/base/words_jp.json'


def words_of(table, lang):
    """The texts of a words table by their title"""
    known = texts(table, lang)
    return {row['title']: known[row['words']] for row in table['rows'] if known.get(row['words'])}


def merge(words, cn, jp):
    """
    Args:
        words (dict[str, list[str]]): What the file has
        cn (dict[str, str]): CN text by title
        jp (dict[str, str]): JP text by title

    Returns:
        dict[str, list[str]]:
    """
    out = {word: list(found) for word, found in words.items()}
    for title, word in cn.items():
        text = jp.get(title)
        if not text or text == word:
            continue
        found = out.setdefault(word, [])
        if not any(text in other for other in found):
            found.append(text)
    return out


def generate(folder):
    cn, jp = load(folder, 'CN', 'words'), load(folder, 'JP', 'words')
    with open(os.path.join(ROOT, OUTPUT), encoding='utf-8') as f:
        words = json.load(f)
    return json.dumps(merge(words, words_of(cn, 'zh-CN'), words_of(jp, 'ja-JP')),
                      indent=0, ensure_ascii=False, sort_keys=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--data', default=os.environ.get('APC_DATA'), required='APC_DATA' not in os.environ,
                        help='AzurPromiliaData checkout, the folder with CN/tables and JP/tables')
    parser.add_argument('--check', action='store_true', help='only report missing words')
    args = parser.parse_args(argv)
    path = os.path.join(ROOT, OUTPUT)
    with open(path, encoding='utf-8') as f:
        old = f.read()
    new = generate(args.data)
    count = len(json.loads(new))
    if new == old:
        print(f'{OUTPUT}: {count} words, unchanged')
        return 0
    if args.check:
        print(f'outdated: {OUTPUT}, {len(json.loads(old))} -> {count} words')
        return 1
    with open(path, 'w', encoding='utf-8', newline='\n') as f:
        f.write(new)
    print(f'updated: {OUTPUT}, {len(json.loads(old))} -> {count} words')
    return 0


if __name__ == '__main__':
    sys.exit(main())
