"""
Screen text compared with CN words only.

The JP client shows other words: `'铲除' in text` is never true there, and nothing says so. The words of the game go
through module/base/words.py (has_word, has_any_word, variants, word_pattern, row_word), which knows the JP text of a CN
word, or through a Keyword (find, find_ocr), which has both names.

The check follows OCR text inside a function: what an OCR call returns, `.ocr_text`, a parameter called `text` or
`ocr_text`, and the names made from them. It reports a CN literal, or a constant of the module made of them, compared
with such text by `in`, `==`, startswith(), endswith(), find(), index(), count(), replace(), split() or a regex.
Fine are a word that the JP client writes the same way (some JP text of words_jp.json holds it, 特殊 or 体力), one
whose JP text the same function names as well or gives to a helper, a list that has JP words of its own (one with
kana), and a name that is set to what a helper made of the text (`text = shop_cn(text)`).

    python -m dev_tools.check_cn_text            the places that are new or fixed since the baseline
    python -m dev_tools.check_cn_text --write    rewrite the baseline; it may only get shorter

A place that is right as it is gets `# cn-only: <reason>` on its line.
"""
import argparse
import ast
import json
import pathlib
import re
import sys

PROJECT_ROOT = pathlib.Path(__file__).resolve().parents[1]
BASELINE = 'dev_tools/cn_text_baseline.txt'
WORDS = 'module/base/words_jp.json'
# The helpers themselves, and what only the CN channels show
SKIP = frozenset({'module/base/words.py', 'module/device/bili_cloud.py'})
SKIP_FUNCTIONS = frozenset({
    'tasks/login/login.py::Login.handle_channel_sdk_login',
    'tasks/login/login.py::Login.handle_bilibili_cloud_lobby',
})
# Names of items, not words of words_jp.json: the JP client has the same characters in them
SAME_NAMES = frozenset({'秘虹', '秘虹晶', '幻彩'})
HAN = re.compile(r'[\u4e00-\u9fff]+')
KANA = re.compile(r'[\u3041-\u30fa]')
CHAR_CLASS = re.compile(r'\[[^\]]*\]')
OCR_CALLS = frozenset({'ocr_single_line', 'ocr_multi_lines', 'detect_and_ocr', 'matched_ocr'})
TEXT_PARAMS = frozenset({'text', 'texts', 'ocr_text'})
TEXT_METHODS = frozenset({'startswith', 'endswith', 'find', 'index', 'count', 'replace', 'split', 'partition',
                          'rpartition', 'removeprefix', 'removesuffix'})
RE_CALLS = frozenset({'search', 'match', 'fullmatch', 'findall', 'finditer', 'sub', 'split'})
HELPERS = frozenset({'has_word', 'has_any_word', 'variants', 'word_pattern', 'is_row', 'row_word'})
COMMENT = 'cn-only:'
TEXT_SOURCE = re.compile(r'\b(' + '|'.join(sorted(OCR_CALLS | TEXT_PARAMS)) + r')\b')


def strings_of(node, constants):
    """The strings of a literal, of a tuple / list / set / dict of them, or of a constant of the module"""
    if isinstance(node, ast.Constant):
        return [node.value] if isinstance(node.value, str) else []
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        return [s for item in node.elts for s in strings_of(item, constants)]
    if isinstance(node, ast.Dict):
        return [s for item in node.keys if item is not None for s in strings_of(item, constants)]
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.BitOr)):
        return strings_of(node.left, constants) + strings_of(node.right, constants)
    if isinstance(node, ast.JoinedStr):
        return [s for item in node.values for s in strings_of(item, constants)]
    if isinstance(node, ast.Starred):
        return strings_of(node.value, constants)
    if isinstance(node, ast.Name):
        return constants.get(node.id, [])
    if isinstance(node, ast.Call):
        name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, 'id', '')
        if name in ('compile', 'frozenset', 'set', 'tuple', 'list', 'dict'):
            return strings_of(node.args[0], constants) if node.args else []
        if name in ('items', 'keys') and isinstance(node.func, ast.Attribute):
            return strings_of(node.func.value, constants)
    return []


def names_in(target):
    return [n.id for n in ast.walk(target) if isinstance(n, ast.Name)]


class FunctionCheck:
    def __init__(self, function, constants, words, same):
        self.constants = dict(constants)
        self.words = words
        self.same = same
        self.hits = []
        args = function.args
        self.tainted = {a.arg for a in [*args.posonlyargs, *args.args, *args.kwonlyargs] if a.arg in TEXT_PARAMS}
        self.nodes = list(ast.walk(function))
        self.known = {n.value for n in self.nodes if isinstance(n, ast.Constant) and isinstance(n.value, str)}
        # Words the function also looks for in every language
        self.helped = {s for n in self.nodes if isinstance(n, ast.Call) and getattr(n.func, 'id', '') in HELPERS
                       for a in n.args for s in strings_of(a, self.constants) if HAN.search(s)}

    def is_text(self, node):
        """If an expression is OCR text or made of it; what a helper returns for it is not"""
        if isinstance(node, ast.Name):
            return node.id in self.tainted
        if isinstance(node, ast.Attribute):
            return node.attr == 'ocr_text' or self.is_text(node.value)
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Attribute):
                if node.func.attr in OCR_CALLS:
                    return True
                if node.func.attr == 'join':
                    return any(self.is_text(a) for a in node.args)
                if node.func.attr in ('format_result', 'group'):
                    return False
                return self.is_text(node.func.value)
            if getattr(node.func, 'id', '') in ('str', 'sorted', 'list', 'normalize', 'cjk'):
                return any(self.is_text(a) for a in node.args)
            return False
        if isinstance(node, (ast.GeneratorExp, ast.ListComp, ast.SetComp)):
            return self.is_text(node.elt)
        if isinstance(node, ast.Subscript):
            return self.is_text(node.value)
        if isinstance(node, (ast.BinOp,)):
            return self.is_text(node.left) or self.is_text(node.right)
        if isinstance(node, ast.BoolOp):
            return any(self.is_text(v) for v in node.values)
        if isinstance(node, ast.IfExp):
            return self.is_text(node.body) or self.is_text(node.orelse)
        return False

    def bind(self, target, value):
        """Returns True if a name became text or a list of CN words that was not"""
        changed = False
        if self.is_text(value):
            for name in names_in(target):
                if name not in self.tainted:
                    self.tainted.add(name)
                    changed = True
        elif isinstance(target, ast.Name) or isinstance(target, ast.Tuple):
            found = [s for s in strings_of(value, self.constants) if HAN.search(s)]
            # the first name of `for word, level in WORDS.items()`
            name = target.id if isinstance(target, ast.Name) else getattr(target.elts[0], 'id', None)
            if found and name and not self.constants.get(name):
                self.constants[name] = found
                changed = True
        return changed

    def cleaned(self):
        """Names the function sets to what a helper made of the text"""
        out = set()
        for node in self.nodes:
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call) and not self.is_text(node.value) \
                    and any(self.is_text(a) for call in ast.walk(node.value) if isinstance(call, ast.Call)
                            for a in call.args):
                out |= {t.id for t in node.targets if isinstance(t, ast.Name)}
        return out

    def follow(self):
        self.tainted -= self.cleaned()
        for _ in range(8):
            changed = False
            for node in self.nodes:
                if isinstance(node, ast.Assign):
                    for target in node.targets:
                        changed |= self.bind(target, node.value)
                elif isinstance(node, (ast.AnnAssign, ast.NamedExpr)) and node.value is not None:
                    changed |= self.bind(node.target, node.value)
                elif isinstance(node, (ast.For, ast.comprehension)):
                    changed |= self.bind(node.target, node.iter)
            if not changed:
                break

    def fine(self, word):
        """If the JP client writes the word the same way, or the function names its JP text next to it"""
        if word not in self.same:
            corpus = self.words.get(word) or [text for texts in self.words.values() for text in texts]
            self.same[word] = any(word in text for text in corpus)
        return (self.same[word] or any(text in self.known for text in self.words.get(word, ()))
                or any(helped in word for helped in self.helped))

    def report(self, node, strings, regex=False):
        everything = ''.join(strings)
        if KANA.search(everything):
            return
        for string in strings:
            for word in (HAN.findall(CHAR_CLASS.sub(' ', string)) if regex else [string]):
                if not HAN.search(word) or self.fine(word):
                    continue
                if regex and any(jp in everything for jp in self.words.get(word, ())):
                    continue
                self.hits.append((node.lineno, word))

    def run(self):
        self.follow()
        for node in self.nodes:
            if isinstance(node, ast.Compare) and len(node.ops) == 1:
                left, op, right = node.left, node.ops[0], node.comparators[0]
                if isinstance(op, (ast.In, ast.NotIn, ast.Eq, ast.NotEq)):
                    if self.is_text(right):
                        self.report(node, strings_of(left, self.constants))
                    elif self.is_text(left):
                        self.report(node, strings_of(right, self.constants))
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                name, owner = node.func.attr, node.func.value
                if name in RE_CALLS and isinstance(owner, ast.Name) and owner.id == 're':
                    if len(node.args) > 1 and any(self.is_text(a) for a in node.args[1:]):
                        self.report(node, strings_of(node.args[0], self.constants), regex=True)
                elif name in RE_CALLS and any(self.is_text(a) for a in node.args) and not self.is_text(owner):
                    self.report(node, strings_of(owner, self.constants), regex=True)
                elif name in TEXT_METHODS and self.is_text(owner) and node.args:
                    self.report(node, strings_of(node.args[0], self.constants))
        return self.hits


def functions_of(tree):
    """(qualified name, node) of the functions of a module, a nested one belongs to its outer one"""
    def walk(node, prefix):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                yield f'{prefix}{child.name}', child
            elif isinstance(child, ast.ClassDef):
                yield from walk(child, f'{prefix}{child.name}.')
            elif not isinstance(child, ast.expr):
                yield from walk(child, prefix)
    return walk(tree, '')


def find_cn_text(root=PROJECT_ROOT):
    """
    Returns:
        dict[str, int]: 'file::function::word' -> line of the first such comparison
    """
    words = json.loads((root / WORDS).read_text(encoding='utf-8')) if (root / WORDS).exists() else {}
    found = {}
    same = dict.fromkeys(SAME_NAMES, True)
    for base in ('tasks', 'module'):
        for file in sorted((root / base).rglob('*.py')):
            rel = file.relative_to(root).as_posix()
            if rel in SKIP or '/keywords/' in rel or rel.endswith('_model.py'):
                continue
            source = file.read_text(encoding='utf-8')
            if not HAN.search(source) or not TEXT_SOURCE.search(source):
                continue
            tree = ast.parse(source, filename=str(file))
            lines = source.splitlines()
            constants = {}
            for node in ast.walk(tree):
                if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name) \
                        and node.targets[0].id.isupper():
                    strings = strings_of(node.value, constants)
                    if any(HAN.search(s) for s in strings):
                        constants[node.targets[0].id] = strings
            for name, function in functions_of(tree):
                if f'{rel}::{name}' in SKIP_FUNCTIONS:
                    continue
                body = '\n'.join(lines[function.lineno - 1:function.end_lineno])
                if not TEXT_SOURCE.search(body):
                    continue
                for line, word in FunctionCheck(function, constants, words, same).run():
                    if COMMENT in lines[line - 1]:
                        continue
                    found.setdefault(f'{rel}::{name}::{word}', line)
    return found


def baseline_read(root=PROJECT_ROOT):
    file = root / BASELINE
    if not file.exists():
        return []
    return [line for line in file.read_text(encoding='utf-8').splitlines() if line and not line.startswith('#')]


def check_cn_text(root=PROJECT_ROOT):
    """
    Returns:
        list[str]: Errors: places that are not in the baseline, and lines of the baseline without a place
    """
    found = find_cn_text(root)
    known = set(baseline_read(root))
    errors = []
    for key, line in found.items():
        if key not in known:
            rel, name, word = key.split('::', 2)
            errors.append(f'{rel}:{line}: {name}() compares screen text with the CN word {word!r}, which the JP client '
                          f'does not show: use has_word() of module/base/words.py (JP text in {WORDS}), or put '
                          f'`# {COMMENT} <reason>` on the line')
    for key in sorted(known - set(found)):
        errors.append(f'{BASELINE}: fixed or moved, delete this line: {key}')
    return errors


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--write', action='store_true', help='rewrite the baseline')
    args = parser.parse_args()
    if args.write:
        found = find_cn_text()
        old = set(baseline_read())
        new = sorted(found) if not old else sorted(set(found) & old)
        (PROJECT_ROOT / BASELINE).write_text(
            '# Screen text still compared with CN words only, see dev_tools/check_cn_text.py. This list may only get\n'
            '# shorter: whoever fixes a place deletes its line. file::function::word\n' + '\n'.join(new) + '\n',
            encoding='utf-8')
        print(f'{len(new)} places in {BASELINE}')
        return 0
    errors = check_cn_text()
    print('\n'.join(errors) or f'No new CN-only comparison, {len(baseline_read())} known')
    return 1 if errors else 0


if __name__ == '__main__':
    sys.exit(main())
