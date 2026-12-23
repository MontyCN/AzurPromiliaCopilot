"""
APC static code-quality guardrails (runs in CI and `tests/base/test_static_guards.py`).

Catches bug classes that Ruff's generic rules cannot see on their own:
1. Passing a `ClickButton` (or any object lacking `.match()`) to `appear()` / `appear_then_click()` /
   `match_template()` / `image_color_count()` — prevents runtime `AttributeError: 'ClickButton' object
   has no attribute 'match'`.
2. Any `time.sleep()` or `from time import sleep` inside `tasks/` (outside explicitly allowlisted
   non-UI files: background frame reader thread & external desktop browser login tool).
10. Inverted or out-of-bounds 1280x720 coordinate boxes in `ClickButton((x1, y1, x2, y2))` /
    `Ocr((x1, y1, x2, y2))` / `DigitCounter((x1, y1, x2, y2))`.
4. OCR abuse (ALAS / StarRailCopilot template-first discipline):
   - Zero `Ocr` / `Digit` / `DigitCounter` / `Duration` construction in `tasks/base/page.py` and `tasks/base/ui.py`.
   - Frozen `POPUP_OCR_ALLOWLIST` on `tasks/base/popup.py` (`ui_additional` hot path): fixed popups/headers/buttons
     must be `.webp` `Asset` templates extracted via `python -m dev_tools.asset`.
   - Strict `1280x720` OCR area budget (`<= 420,000 px`, <= 45% of screen) and ban on dynamic full-frame
     `Ocr((0, 0, w, h))` gameplay OCR outside the frozen `LARGE_OCR_ALLOWLIST`.
   - Every `Ocr` / `Digit` / `DigitCounter` / `Duration` in `tasks/` must declare an explicit `name='...'` for
     runtime `[<NAME> 0.058s]` profiling, and fixed literal boxes must be module-level constants rather than
     recreated inside functions or `self.loop()` bodies.
5. Calls to nonexistent methods on statically known Alasio Timer values, checked
   against the installed framework API rather than a global method-name ban.
6. Screen text compared with a CN word only, which the JP client never shows: see `dev_tools/check_cn_text.py`.
7. Conflict markers of a merge left in any tracked text file.
   The places known today are in `dev_tools/cn_text_baseline.txt`; that list may only get shorter.
"""
import ast
import importlib
import pathlib
import subprocess
import sys
from typing import List

PROJECT_ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from dev_tools.check_cn_text import check_cn_text  # noqa: E402
from module.base.button import ClickButton  # noqa: E402
from alasio.base.timer import Timer  # noqa: E402

SLEEP_ALLOWLIST = frozenset({
    # Background screenshot producer thread pacing (produces frames, not a UI wait)
    'tasks/combat/controller.py',
    # Interactive desktop browser login tool polling external Chrome window cookies while user signs in
    'tasks/tool/cloud_login.py',
})

TEMPLATE_MATCH_METHODS = frozenset({
    'appear',
    'appear_then_click',
    'match_template',
    'image_color_count',
})

BOX_CTORS = frozenset({
    'ClickButton',
    'Ocr',
    'Digit',
    'DigitCounter',
})

OCR_CTORS = frozenset({
    'Ocr',
    'Digit',
    'DigitCounter',
    'Duration',
    'PriceOcr',
    'PriceBarOcr',
    'LimitOcr',
})

# Maximum single Ocr region area (45% of 1280x720 = 414,720 px -> 420,000 px cap).
# Full-screen gameplay/minigame/combat OCR is strictly banned; only dynamic 2D map label canvases,
# external channel/cloud app lobbies, and dynamic multi-column event/trial/shop content panes are allowlisted.
MAX_OCR_AREA_PX = 420_000
LARGE_OCR_ALLOWLIST = frozenset({
    ('tasks/freebies/event.py', 'OCR_EVENT_CLAIM'),
    ('tasks/freebies/trial.py', 'OCR_HERO_TRIAL_CONTENT'),
    ('tasks/home/scene.py', 'OCR_RARE_GRID'),
    ('tasks/login/login.py', 'OCR_CHANNEL_SDK'),
    ('tasks/login/login.py', 'OCR_BILI_CLOUD_LOBBY'),
    ('tasks/map/bigmap/bigmap.py', 'OCR_LABELS'),
    ('tasks/map/bigmap/bigmap.py', 'OCR_WORLDMAP'),
    # Pre-cropped upscaled kibo name badge patch (`up` is a small sub-crop, not a 1280x720 frame)
    ('tasks/kibo/catch.py', 'OCR_CATCH_UP_PATCH'),
})

ZERO_OCR_BASE_FILES = frozenset({
    'tasks/base/page.py',
    'tasks/base/ui.py',
})

# Frozen allowlist for tasks/base/popup.py (runs on ui_additional hot path).
# Never add fixed-UI headers/buttons here; extract a .webp Asset via `python -m dev_tools.asset` instead.
POPUP_OCR_ALLOWLIST = frozenset({
    'OCR_STORY_SUMMARY',
    'OCR_CLICK_BLANK',
    'OCR_EGG_OBTAINED_TITLE',
    'OCR_EGG_OBTAINED_NAME',
    'OCR_MINIGAME_REWARD',
    'OCR_MINIGAME_START',
    'OCR_EXPLORE_SECRET',
    # The text of a forced guide, one of 200: read only once its star and its bubble were found by template
    'OCR_GUIDE_SPOT',
    # 跳过引导 of the game, nobody has a frame of it. Read once a second while a guide waits for it
    'OCR_GUIDE_SKIP',
    'OCR_PUZZLE_GRID',
    'OCR_PUZZLE_GRID_EDITOR',
})

FORBIDDEN_ATTR_TYPOS = {
    'nav_mounted': 'MapControl uses `nav_riding` / `is_mounted()` / `ensure_on_foot()`, never `nav_mounted`',
}


def _num_val(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        inner = _num_val(node.operand)
        if inner is not None:
            return -inner
    return None


def check_click_button_in_appear(root: pathlib.Path = PROJECT_ROOT) -> List[str]:
    """Fail if any `.appear*()` / `.match_template()` call passes a `ClickButton`."""
    errors: List[str] = []
    for base in ('tasks', 'module'):
        base_dir = root / base
        if not base_dir.is_dir():
            continue
        for py in sorted(base_dir.rglob('*.py')):
            rel = py.relative_to(root).as_posix()
            try:
                tree = ast.parse(py.read_text(encoding='utf-8'), filename=str(py))
            except SyntaxError as e:
                errors.append(f'{rel}: SyntaxError: {e}')
                continue

            # Local ClickButton assignments inside this file (catches even non-uppercase locals)
            local_click_buttons = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call):
                    fn = node.value.func
                    fname = fn.id if isinstance(fn, ast.Name) else (fn.attr if isinstance(fn, ast.Attribute) else '')
                    if fname == 'ClickButton':
                        for tgt in node.targets:
                            if isinstance(tgt, ast.Name):
                                local_click_buttons.add(tgt.id)

            mod = None
            mod_name = '.'.join(py.relative_to(root).with_suffix('').parts)
            for node in ast.walk(tree):
                if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
                    continue
                if node.func.attr not in TEMPLATE_MATCH_METHODS or not node.args:
                    continue
                arg0 = node.args[0]
                if isinstance(arg0, ast.Name):
                    if arg0.id in local_click_buttons:
                        errors.append(
                            f'{rel}:{node.lineno}: `{node.func.attr}({arg0.id})` passes a ClickButton '
                            f'(no .match() method); use `click_interval({arg0.id}, ...)` or a template ButtonWrapper.'
                        )
                        continue
                    if arg0.id.isupper():
                        if mod is None:
                            try:
                                mod = importlib.import_module(mod_name)
                            except Exception:
                                continue
                        obj = getattr(mod, arg0.id, None)
                        if isinstance(obj, ClickButton):
                            errors.append(
                                f'{rel}:{node.lineno}: `{node.func.attr}({arg0.id})` passes imported ClickButton '
                                f'(no .match() method); use `click_interval({arg0.id}, ...)` or a template asset.'
                            )
                elif isinstance(arg0, ast.Attribute) and arg0.attr.isupper() and isinstance(arg0.value, ast.Name):
                    if mod is None:
                        try:
                            mod = importlib.import_module(mod_name)
                        except Exception:
                            continue
                    owner = getattr(mod, arg0.value.id, None)
                    obj = getattr(owner, arg0.attr, None) if owner is not None else None
                    if isinstance(obj, ClickButton):
                        errors.append(
                            f'{rel}:{node.lineno}: `{node.func.attr}({arg0.value.id}.{arg0.attr})` '
                            f'passes a ClickButton.'
                        )
    return errors


def check_no_sleep_in_tasks(root: pathlib.Path = PROJECT_ROOT) -> List[str]:
    """Fail if any non-allowlisted file in `tasks/` calls `time.sleep()` or `sleep()`."""
    errors: List[str] = []
    tasks_dir = root / 'tasks'
    if not tasks_dir.is_dir():
        return errors
    for py in sorted(tasks_dir.rglob('*.py')):
        rel = py.relative_to(root).as_posix()
        if rel in SLEEP_ALLOWLIST:
            continue
        tree = ast.parse(py.read_text(encoding='utf-8'), filename=str(py))
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and node.attr == 'sleep':
                if isinstance(node.value, ast.Name) and node.value.id == 'time':
                    errors.append(
                        f'{rel}:{node.lineno}: forbidden `time.sleep` in tasks/; '
                        f'use screenshot-driven `for _ in self.loop():` + `Timer` or `TouchBuilder.wait()`.'
                    )
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == 'sleep':
                errors.append(
                    f'{rel}:{node.lineno}: forbidden `sleep()` in tasks/; '
                    f'use screenshot-driven `for _ in self.loop():` + `Timer`.'
                )
    return errors


def check_box_coordinates(root: pathlib.Path = PROJECT_ROOT) -> List[str]:
    """Fail if any literal 4-tuple box passed to ClickButton / Ocr / DigitCounter is inverted or out of 1280x720."""
    errors: List[str] = []
    for base in ('tasks', 'module'):
        base_dir = root / base
        if not base_dir.is_dir():
            continue
        for py in sorted(base_dir.rglob('*.py')):
            rel = py.relative_to(root).as_posix()
            tree = ast.parse(py.read_text(encoding='utf-8'), filename=str(py))
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call) or not node.args:
                    continue
                fn = node.func
                fname = fn.id if isinstance(fn, ast.Name) else (fn.attr if isinstance(fn, ast.Attribute) else '')
                if fname not in BOX_CTORS:
                    continue
                arg0 = node.args[0]
                if isinstance(arg0, ast.Tuple) and len(arg0.elts) == 4:
                    vals = [_num_val(e) for e in arg0.elts]
                    if all(v is not None for v in vals):
                        x1, y1, x2, y2 = vals
                        if x1 < 0 or y1 < 0 or x2 > 1280 or y2 > 720 or x1 >= x2 or y1 >= y2:
                            errors.append(
                                f'{rel}:{node.lineno}: invalid {fname} area ({x1}, {y1}, {x2}, {y2}) for 1280x720.'
                            )
    return errors


def check_forbidden_attr_typos(root: pathlib.Path = PROJECT_ROOT) -> List[str]:
    """Fail if any file in `tasks/` or `module/` references known non-existent state attribute typos."""
    errors: List[str] = []
    for base in ('tasks', 'module'):
        base_dir = root / base
        if not base_dir.is_dir():
            continue
        for py in sorted(base_dir.rglob('*.py')):
            rel = py.relative_to(root).as_posix()
            tree = ast.parse(py.read_text(encoding='utf-8'), filename=str(py))
            for node in ast.walk(tree):
                if isinstance(node, ast.Attribute) and node.attr in FORBIDDEN_ATTR_TYPOS:
                    errors.append(f'{rel}:{node.lineno}: `{node.attr}` is invalid ({FORBIDDEN_ATTR_TYPOS[node.attr]}).')
                elif (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Name)
                    and node.func.id in ('getattr', 'hasattr', 'setattr')
                    and len(node.args) >= 2
                    and isinstance(node.args[1], ast.Constant)
                    and node.args[1].value in FORBIDDEN_ATTR_TYPOS
                ):
                    bad = node.args[1].value
                    errors.append(
                        f'{rel}:{node.lineno}: `{node.func.id}(..., {bad!r})` is invalid ({FORBIDDEN_ATTR_TYPOS[bad]}).'
                    )
    return errors


def check_ocr_discipline(root: pathlib.Path = PROJECT_ROOT) -> List[str]:
    """
    Enforce ALAS / StarRailCopilot template-first OCR discipline across `tasks/`:
    1. Zero `Ocr` / `Digit` / `DigitCounter` / `Duration` construction in `tasks/base/page.py` and `tasks/base/ui.py`.
    2. Frozen `POPUP_OCR_ALLOWLIST` in `tasks/base/popup.py` (any new popup/header/button must be an `Asset` template).
    3. `Ocr` area budget `<= 420,000 px` (<= 45% of 1280x720) & ban dynamic full-frame `(0, 0, w, h)` outside
       `LARGE_OCR_ALLOWLIST`.
    4. Every `Ocr` / `Digit` / `DigitCounter` / `Duration` in `tasks/` must pass an explicit `name=...`.
    5. Fixed literal-tuple `Ocr((x1, y1, x2, y2))` boxes must be module-level constants, never constructed inside
       functions or `self.loop()` bodies.
    """
    errors: List[str] = []
    tasks_dir = root / 'tasks'
    if not tasks_dir.is_dir():
        return errors

    for py in sorted(tasks_dir.rglob('*.py')):
        rel = py.relative_to(root).as_posix()
        try:
            tree = ast.parse(py.read_text(encoding='utf-8'), filename=str(py))
        except SyntaxError as e:
            errors.append(f'{rel}: SyntaxError: {e}')
            continue

        # Map Call node id -> assigned variable name (if any) and whether inside a function/method
        assigned_name = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call):
                for tgt in node.targets:
                    if isinstance(tgt, ast.Name):
                        assigned_name[id(node.value)] = tgt.id
                        break

        in_func_calls = set()
        for fn_node in (n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))):
            for sub in ast.walk(fn_node):
                if isinstance(sub, ast.Call):
                    in_func_calls.add(id(sub))

        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not node.args:
                continue
            fn = node.func
            fname = fn.id if isinstance(fn, ast.Name) else (fn.attr if isinstance(fn, ast.Attribute) else '')
            if fname not in OCR_CTORS:
                continue

            # Rule 1: Zero OCR construction in page.py and ui.py
            if rel in ZERO_OCR_BASE_FILES:
                errors.append(
                    f'{rel}:{node.lineno}: forbidden `{fname}(...)` in `{rel}`; '
                    f'page graph and UI routing must use `.webp` `Asset` templates (`dev_tools.asset`).'
                )
                continue

            # Extract explicit name=... keyword
            ocr_label = None
            has_name_kw = False
            for kw in node.keywords:
                if kw.arg == 'name':
                    has_name_kw = True
                    if isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                        ocr_label = kw.value.value
                    break
            var_name = assigned_name.get(id(node)) or ocr_label or ''

            # Rule 2: Frozen tasks/base/popup.py OCR allowlist
            if rel in ('tasks/base/popup.py', 'tasks/base/guide.py') and var_name not in POPUP_OCR_ALLOWLIST:
                errors.append(
                    f'{rel}:{node.lineno}: new `{fname}` ({var_name or "unnamed"}) is forbidden in '
                    f'`tasks/base/popup.py` (`ui_additional` hot path); extract a `.webp` `Asset` template '
                    f'via `python -m dev_tools.asset`.'
                )

            # Rule 4: Explicit name=... required for runtime `[NAME 0.058s]` observability
            if not has_name_kw:
                errors.append(
                    f'{rel}:{node.lineno}: `{fname}(...)` must specify `name=...` so OCR latency logs are traceable.'
                )

            arg0 = node.args[0]
            if isinstance(arg0, ast.Tuple) and len(arg0.elts) == 4:
                vals = [_num_val(e) for e in arg0.elts]
                if all(v is not None for v in vals):
                    x1, y1, x2, y2 = vals
                    area = (x2 - x1) * (y2 - y1)
                    # Rule 3a: Literal area budget <= 420,000 px
                    if area > MAX_OCR_AREA_PX and (rel, var_name) not in LARGE_OCR_ALLOWLIST:
                        errors.append(
                            f'{rel}:{node.lineno}: `{var_name or fname}` box ({x1}, {y1}, {x2}, {y2}) covers '
                            f'{int(area)} px (> {MAX_OCR_AREA_PX} px budget); crop tightly to the dynamic text '
                            f'or replace fixed UI checks with a `.webp` `Asset` template.'
                        )
                    # Rule 5: Ban inline constant-box Ocr((x1, y1, x2, y2)) inside functions/loops
                    if id(node) in in_func_calls:
                        errors.append(
                            f'{rel}:{node.lineno}: fixed-box `{fname}(({x1}, {y1}, {x2}, {y2}), ...)` inside a '
                            f'function/loop; hoist to a module-level `OCR_*` constant (or use an `Asset` template).'
                        )
                else:
                    # Rule 3b: Ban dynamic full-frame Ocr((0, 0, w, h)) outside LARGE_OCR_ALLOWLIST
                    if (
                        fname == 'Ocr'
                        and vals[0] == 0
                        and vals[1] == 0
                        and (rel, var_name) not in LARGE_OCR_ALLOWLIST
                        and (rel, ocr_label or '') not in LARGE_OCR_ALLOWLIST
                    ):
                        errors.append(
                            f'{rel}:{node.lineno}: full-frame `{fname}((0, 0, ...))` is forbidden; '
                            f'use `.webp` `Asset` templates or crop tightly to the dynamic text region.'
                        )
    return errors


class _TimerApiVisitor(ast.NodeVisitor):
    """Small, conservative binding tracker; unknown values are deliberately unchecked."""

    def __init__(self, methods, fluent):
        self.methods, self.fluent = methods, fluent
        self.bindings, self.writes, self.errors = {}, {}, []
        self.method_scope = None

    @staticmethod
    def key(node):
        if isinstance(node, ast.Name):
            return node.id
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == 'self':
            return f'self.{node.attr}'
        return None

    def kind(self, node):
        if isinstance(node, ast.Attribute):
            owner = self.kind(node.value)
            if owner == 'alasio-package' and node.attr == 'base':
                return 'alasio-base'
            if owner == 'alasio-base' and node.attr == 'timer':
                return 'timer-module'
            if owner == 'timer-module' and node.attr == 'Timer':
                return 'constructor'
            if owner == 'typing-module' and node.attr in ('Optional', 'Annotated', 'Union'):
                return node.attr
        if isinstance(node, ast.Call):
            if self.kind(node.func) == 'constructor':
                return 'timer'
            if isinstance(node.func, ast.Attribute) and node.func.attr in self.fluent:
                if self.kind(node.func.value) in ('timer', 'constructor'):
                    return 'timer'
        return self.bindings.get(self.key(node))

    def annotation(self, node):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            try:
                node = ast.parse(node.value, mode='eval').body
            except SyntaxError:
                return None
        if self.kind(node) == 'constructor':
            return 'timer'
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
            return self.timer_union([node.left, node.right])
        if isinstance(node, ast.Subscript):
            wrapper = self.kind(node.value)
            parts = node.slice.elts if isinstance(node.slice, ast.Tuple) else [node.slice]
            if wrapper in ('Optional', 'Annotated'):
                return self.annotation(parts[0])
            if wrapper == 'Union':
                return self.timer_union(parts)
        return None

    def timer_union(self, parts):
        if any(self.annotation(part) == 'timer' for part in parts) and all(
            self.annotation(part) == 'timer' or isinstance(part, ast.Constant) and part.value is None
            for part in parts
        ):
            return 'timer'
        return None

    def bind(self, node, kind=None):
        key = self.key(node)
        if key is not None:
            self.bindings[key] = kind
            if key.startswith('self.'):
                self.writes.setdefault(key, set()).add(kind)
        elif isinstance(node, (ast.Tuple, ast.List)):
            for item in node.elts:
                self.bind(item)

    def visit_ImportFrom(self, node):
        for alias in node.names:
            kind = None
            if node.module == 'alasio.base.timer' and alias.name == 'Timer':
                kind = 'constructor'
            elif node.module in ('typing', 'typing_extensions') and alias.name in ('Optional', 'Annotated', 'Union'):
                kind = alias.name
            self.bindings[alias.asname or alias.name] = kind

    def visit_Import(self, node):
        for alias in node.names:
            kind = 'timer-module' if alias.name == 'alasio.base.timer' and alias.asname else None
            if alias.name == 'alasio.base.timer' and not alias.asname:
                kind = 'alasio-package'
            if alias.name in ('typing', 'typing_extensions'):
                kind = 'typing-module'
            self.bindings[alias.asname or alias.name.split('.')[0]] = kind

    def visit_Call(self, node):
        if isinstance(node.func, ast.Attribute) and self.kind(node.func.value) in ('timer', 'constructor'):
            if not node.func.attr.startswith('_') and node.func.attr not in self.methods:
                hint = ' Use current_time() for elapsed seconds.' if node.func.attr == 'current' else ''
                self.errors.append((node.lineno, f'Timer.{node.func.attr}() is not in the installed Timer API.{hint}'))
        self.generic_visit(node)

    def visit_Assign(self, node):
        self.visit(node.value)
        kind = self.kind(node.value)
        for target in node.targets:
            self.bind(target, kind)

    def visit_AnnAssign(self, node):
        self.visit(node.annotation)
        if node.value is not None:
            self.visit(node.value)
        self.bind(node.target, self.annotation(node.annotation) or self.kind(node.value))

    def visit_AugAssign(self, node):
        self.generic_visit(node)
        self.bind(node.target)

    def visit_NamedExpr(self, node):
        self.visit_Assign(ast.Assign(targets=[node.target], value=node.value))

    @staticmethod
    def local_nodes(node, include_comprehensions=False):
        yield node
        scopes = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)
        if not include_comprehensions:
            scopes += (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)
        if not isinstance(node, scopes):
            for child in ast.iter_child_nodes(node):
                yield from _TimerApiVisitor.local_nodes(child, include_comprehensions)

    def visit_FunctionDef(self, node):
        args = [*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs]
        args += [arg for arg in (node.args.vararg, node.args.kwarg) if arg is not None]
        # These expressions use the enclosing namespace, before the function
        # parameters and locals exist. Class-local names apply here, too.
        expressions = [*node.decorator_list, *node.args.defaults, *node.args.kw_defaults,
                       *(arg.annotation for arg in args), node.returns]
        for expression in expressions:
            if expression is not None:
                self.visit(expression)
        outer, method_scope = self.bindings, self.method_scope
        typed = {arg.arg: self.annotation(arg.annotation) for arg in args}
        self.bindings = (method_scope if method_scope is not None else outer).copy()
        self.method_scope = None  # Nested functions close over these function locals.
        # A local binding shadows an imported constructor throughout the function.
        for item in (item for stmt in node.body for item in self.local_nodes(stmt)):
            if isinstance(item, ast.Name) and isinstance(item.ctx, ast.Store):
                self.bindings[item.id] = None
            elif isinstance(item, (ast.Import, ast.ImportFrom)):
                for alias in item.names:
                    self.bindings[alias.asname or alias.name.split('.')[0]] = None
            elif isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                self.bindings[item.name] = None
        self.bindings.update(typed)
        for stmt in node.body:
            self.visit(stmt)
        self.bindings = outer
        self.method_scope = method_scope
        self.bindings[node.name] = None

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_ClassDef(self, node):
        for expression in [*node.decorator_list, *node.bases, *(kw.value for kw in node.keywords)]:
            self.visit(expression)
        outer, previous_scope = self.bindings, self.method_scope
        lexical = previous_scope if previous_scope is not None else outer
        lexical = {key: value for key, value in lexical.items() if not key.startswith('self.')}
        collector = _TimerApiVisitor(self.methods, self.fluent)
        collector.bindings = {key: value for key, value in outer.items() if not key.startswith('self.')}
        collector.method_scope = lexical
        for stmt in node.body:
            collector.visit(stmt)
        fields = {key: 'timer' for key, values in collector.writes.items() if values == {'timer'}}
        for stmt in node.body:
            if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
                if collector.bindings.get(stmt.target.id) == 'timer':
                    fields[f'self.{stmt.target.id}'] = 'timer'
        self.bindings = {key: value for key, value in outer.items() if not key.startswith('self.')}
        # A class body is a namespace, not a closure of its methods. Keep
        # class-local imports/reassignments out of method name resolution.
        self.method_scope = dict(lexical, **fields)
        for stmt in node.body:
            self.visit(stmt)
        self.bindings = outer
        self.method_scope = previous_scope
        self.bindings[node.name] = None

    def branches(self, bodies):
        before, outcomes = self.bindings.copy(), []
        for body in bodies:
            self.bindings = before.copy()
            for stmt in body:
                self.visit(stmt)
            outcomes.append(self.bindings)
        self.bindings = {
            key: value for key, value in outcomes[0].items()
            if all(outcome.get(key) == value for outcome in outcomes)
        }

    def visit_If(self, node):
        self.visit(node.test)
        self.branches([node.body, node.orelse])

    def visit_For(self, node):
        self.visit(node.iter)
        self.bind(node.target)
        self.branches([[], node.body + node.orelse])

    visit_AsyncFor = visit_For

    def visit_While(self, node):
        self.visit(node.test)
        self.branches([[], node.body + node.orelse])

    def visit_Try(self, node):
        self.branches([[], node.body + node.orelse, *[[handler] for handler in node.handlers]])
        for stmt in node.finalbody:
            self.visit(stmt)

    def visit_ExceptHandler(self, node):
        if node.name:
            self.bindings[node.name] = None
        for stmt in node.body:
            self.visit(stmt)

    def visit_With(self, node):
        for item in node.items:
            self.visit(item.context_expr)
            self.bind(item.optional_vars)
        for stmt in node.body:
            self.visit(stmt)

    visit_AsyncWith = visit_With

    def visit_comprehension_scope(self, node):
        outer, self.bindings = self.bindings, self.bindings.copy()
        for generator in node.generators:
            self.visit(generator.iter)
            self.bind(generator.target)
            for condition in generator.ifs:
                self.visit(condition)
        for value in (node.key, node.value) if isinstance(node, ast.DictComp) else (node.elt,):
            self.visit(value)
        self.bindings = outer
        # Unlike generator targets, walrus targets bind in the enclosing
        # scope. Zero iterations are possible, so discard their type there.
        for item in self.local_nodes(node, include_comprehensions=True):
            if isinstance(item, ast.NamedExpr):
                self.bind(item.target)

    visit_ListComp = visit_SetComp = visit_DictComp = visit_GeneratorExp = visit_comprehension_scope

    def visit_Lambda(self, node):
        for default in [*node.args.defaults, *node.args.kw_defaults]:
            if default is not None:
                self.visit(default)
        outer, self.bindings = self.bindings, self.bindings.copy()
        method_scope, self.method_scope = self.method_scope, None
        if method_scope is not None:
            self.bindings = method_scope.copy()
        for arg in [*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs, node.args.vararg, node.args.kwarg]:
            if arg is not None:
                self.bindings[arg.arg] = None
        self.visit(node.body)
        self.bindings = outer
        self.method_scope = method_scope


def check_timer_api(root: pathlib.Path = PROJECT_ROOT) -> List[str]:
    """Check known Timer calls in tasks/module; no imports of the inspected files."""
    methods = {name for name in dir(Timer) if not name.startswith('_') and callable(getattr(Timer, name))}
    fluent = {
        name for name in methods
        if str(getattr(getattr(Timer, name), '__annotations__', {}).get('return', '')).split('.')[-1]
        in ('Self', 'Timer')
    }
    errors = []
    for base in ('tasks', 'module'):
        for py in sorted((root / base).rglob('*.py')):
            visitor = _TimerApiVisitor(methods, fluent)
            visitor.visit(ast.parse(py.read_text(encoding='utf-8'), filename=str(py)))
            rel = py.relative_to(root).as_posix()
            errors.extend(f'{rel}:{line}: {message}' for line, message in visitor.errors)
    return errors


def check_conflict_markers(root: pathlib.Path = PROJECT_ROOT) -> List[str]:
    """
    Lines that a merge left behind in a tracked text file, docs and data included (12-22: docs/FEATURES.md was
    committed with both sides in it). `=======` alone is a heading in Markdown and no proof.
    A folder that is no checkout has no tracked files. In a checkout, git that fails is an error, not a pass.
    """
    if not (root / '.git').exists():
        return []
    result = subprocess.run(
        ['git', '-c', 'core.quotePath=false', 'grep', '-nIE', '^(<<<<<<< |>>>>>>> )'], cwd=root, capture_output=True,
        text=True, encoding='utf-8', errors='replace')
    # 0: found, 1: nothing found
    if result.returncode > 1:
        return [f'Conflict markers not checked, git grep failed: {result.stderr.strip()}']
    return [f'{":".join(line.split(":", 2)[:2])}: conflict marker of a merge' for line in result.stdout.splitlines()]


# They draw maps, no screenshot is in the picture
IMAGE_WRITE_ALLOWLIST = {'tasks/explore/report.py', 'tasks/map/bigmap/generate.py', 'tasks/stroll/draw.py'}
IMAGE_WRITERS = {'image_save', 'imwrite'}
# The one exception of the mask, `playing=`: passed on by save_frame(), said by a look at the HUD of the minigame
PLAYING_PASSED_ON = 'module/base/frames.py'
PLAYING_CHECK = '_mg_is_challenge_hud'
# A PrivateSheet masks each cut-out as it takes it, save_sheet() alone writes one
SHEET_WRITER = 'module/base/frames.py'


def check_saved_screenshots(root: pathlib.Path = PROJECT_ROOT) -> List[str]:
    """
    Fail if tasks/ or module/ write a picture that is not `privacy_mask(...)`, written right in the call.

    Players attach what is below log/ to issues: the UID, the nickname and the phone number must not be on it.
    `save_frame()` of module/base/frames.py does it for its callers.
    """
    errors: List[str] = []
    hint = 'use `save_frame()`, or `image_save(file, privacy_mask(image))`: players post what is below log/'
    for folder in ('module', 'tasks'):
        for py in sorted((root / folder).rglob('*.py')):
            rel = py.relative_to(root).as_posix()
            if rel in IMAGE_WRITE_ALLOWLIST:
                continue
            text = py.read_text(encoding='utf-8')
            if not any(word in text for word in (*IMAGE_WRITERS, 'fromarray', 'privacy_mask', 'save_frame')):
                continue
            for node in ast.walk(ast.parse(text, filename=str(py))):
                if isinstance(node, ast.ImportFrom):
                    if any(alias.name in IMAGE_WRITERS and alias.asname for alias in node.names):
                        errors.append(f'{rel}:{node.lineno}: a picture writer under another name; {hint}')
                    continue
                if not isinstance(node, ast.Call):
                    continue
                name = _called(node)
                if name in ('privacy_mask', 'save_frame') and rel != PLAYING_PASSED_ON:
                    for keyword in node.keywords:
                        # **options could hide it
                        if keyword.arg is None or (keyword.arg == 'playing' and not (
                                isinstance(keyword.value, ast.Call) and _called(keyword.value) == PLAYING_CHECK)):
                            errors.append(f'{rel}:{node.lineno}: `playing` of `{name}` has to be `{PLAYING_CHECK}()`, '
                                          f'the names of the team are readable otherwise')
                if name == 'fromarray':
                    errors.append(f'{rel}:{node.lineno}: `fromarray` can save a screenshot unmasked; {hint}')
                elif name in IMAGE_WRITERS:
                    picture = node.args[1] if len(node.args) > 1 else None
                    masked = ('privacy_mask', 'masked_sheet') if rel == SHEET_WRITER else ('privacy_mask',)
                    if not (isinstance(picture, ast.Call) and _called(picture) in masked):
                        errors.append(f'{rel}:{node.lineno}: `{name}` of a picture without `privacy_mask`; {hint}')
    return errors


def _called(node: ast.Call) -> str:
    return getattr(node.func, 'attr', getattr(node.func, 'id', ''))


def run_all_checks(root: pathlib.Path = PROJECT_ROOT) -> List[str]:
    return (
        check_click_button_in_appear(root)
        + check_no_sleep_in_tasks(root)
        + check_box_coordinates(root)
        + check_forbidden_attr_typos(root)
        + check_ocr_discipline(root)
        + check_timer_api(root)
        + check_cn_text(root)
        + check_conflict_markers(root)
        + check_saved_screenshots(root)
    )


def main() -> int:
    errors = run_all_checks(PROJECT_ROOT)
    if errors:
        print(f'APC static guards FAILED ({len(errors)} issue(s)):', file=sys.stderr)
        for err in errors:
            print(f'  - {err}', file=sys.stderr)
        return 1
    print(
        'APC static guards passed: 0 ClickButton->appear bugs, 0 forbidden sleeps in tasks/, '
        '0 invalid boxes, 0 OCR discipline violations, 0 invalid Timer API calls, 0 new CN-only text comparisons, '
        '0 conflict markers, 0 unmasked screenshots.'
    )
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
