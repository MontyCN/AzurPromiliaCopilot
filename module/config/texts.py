"""
The names the GUI shows, for the logs and messages of the tasks: read from the generated texts of module/config, so
nothing is written twice.
"""
import functools
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent


@functools.lru_cache(maxsize=None)
def _task_names():
    return json.loads((ROOT / '_index/queue.index.json').read_text(encoding='utf-8'))


@functools.lru_cache(maxsize=None)
def _group_texts():
    texts = {}
    for file in sorted(ROOT.glob('*/*_i18n.json')):
        texts.update(json.loads(file.read_text(encoding='utf-8')))
    return texts


def task_name(task, lang='zh-CN'):
    """
    Returns:
        str: '野外宝箱' of 'Chest', the task itself if it has no name
    """
    return _task_names().get(task, {}).get(lang) or task


def setting_name(group, arg, lang='zh-CN'):
    return _group_texts().get(group, {}).get(arg, {}).get(lang, {}).get('name') or arg


def option_name(group, arg, value, lang='zh-CN'):
    """
    Returns:
        str: The label of an option, the value itself if it is no option
    """
    if isinstance(value, bool):
        return ('开启' if value else '关闭') if lang == 'zh-CN' else ('on' if value else 'off')
    return str(_group_texts().get(group, {}).get(arg, {}).get(lang, {}).get('option_i18n', {}).get(value, value))
