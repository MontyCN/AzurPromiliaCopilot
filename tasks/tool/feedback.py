import io
import os
import platform
import sys
import webbrowser
import zipfile
from datetime import datetime
from pathlib import Path
from urllib.parse import urlencode

from alasio.base.scheduler.task_entry import alasio_task
from alasio.ext import env
from alasio.logger import logger

from module.base.redact import redact
from module.config.portable import export_document
from module.config.texts import option_name, setting_name, task_name
from module.explain import explain
from module.history import DayHistory
from module.notify import CHANNELS, notify_lang, text
from module.pause import PauseRecord, apc_version

ISSUE_URL = 'https://github.com/X-Zero-L/AzurPromiliaCopilot/issues/new'
# Error zips of this config that go into the pack, the newest ones
ERROR_ZIPS = 3
# The end of the log of today, ~3 hours of a busy run
LOG_BYTES = 4 * 1024 * 1024


class FeedbackPack:
    """
    生成反馈包: one zip with what a bug report needs, log/feedback/<time>_<config>.zip, and the issue form filled in as
    far as APC knows. Nothing is uploaded, the player looks at the pack and posts it.

    Not in it: the UID (redacted in logs written before the logger did it, too), keys and logins, the address of the
    device, the name of the user of this computer.
    """

    def __init__(self, config, device=None):
        self.config = config
        self.device = device

    def secrets(self):
        """
        Returns:
            list[str]: Texts that must not be in the pack, longest first
        """
        config = self.config
        words = [config.cross_get('Notify', 'Notify', arg) for arg in ('Key', 'Target')]
        push = str(config.cross_get('Device', 'Error', 'OnePushConfig') or '')
        words += [line.partition(':')[2].strip().strip('\'"') for line in push.splitlines()
                  if line.partition(':')[0].strip() != 'provider']
        words += [str(Path.home())] if len(str(Path.home())) > 5 else []
        return sorted({str(w) for w in words if w and len(str(w)) >= 5}, key=len, reverse=True)

    def clean(self, data):
        """
        Args:
            data (bytes): A log

        Returns:
            str:
        """
        content = redact(data.decode('utf-8', errors='replace'))
        for word in self.secrets():
            content = content.replace(word, '***')
        return content

    def changed_settings(self):
        """
        Returns:
            dict[str, str]: The settings that are not the default: only those an export of the config would carry, which
                leaves out accounts, keys and the device
        """
        out = {}
        for task, groups in export_document({})['settings'].items():
            for group, args in groups.items():
                for arg, default in args.items():
                    value = self.config.cross_get(task, group, arg, default=default)
                    value = list(value) if isinstance(value, tuple) else value
                    if value != default:
                        out[f'{task}.{group}.{arg}'] = value
        return out

    def environment(self):
        config = self.config
        plat = config.cross_get('Alas', 'Game', 'Platform')
        info = {
            'APC': apc_version() or 'unknown',
            'System': f'{platform.system()} {platform.release()} ({platform.machine()})',
            'Python': sys.version.split()[0],
            'Platform': plat,
            'Client': config.cross_get('Alas', 'Game', 'PackageName'),
        }
        if plat == 'cloud_web':
            info['Cloud'] = config.cross_get('Alas', 'CloudGame', 'Provider')
        else:
            info['Screenshot'] = config.cross_get('Device', 'Emulator', 'ScreenshotMethod')
            info['Control'] = config.cross_get('Device', 'Emulator', 'ControlMethod')
        channel = config.cross_get('Notify', 'Notify', 'Channel')
        info['Notify'] = channel if channel in CHANNELS else 'onepush'
        return info

    def summary(self):
        """
        Returns:
            list[str]: What went wrong lately, the first thing a reader wants to know
        """
        lines = []
        for entry in PauseRecord(self.config).load().values():
            lines.append(f'{task_name(entry.task)} ({entry.task}): {explain(entry.reason).title()} | '
                         f'{entry.error}: {entry.detail} | failures {entry.failures}')
        for task, entry in DayHistory(self.config).today()['tasks'].items():
            if entry['failed']:
                last = explain(entry['error']).title() if entry['error'] else '后来成功了'
                lines.append(f'{task_name(task)} ({task}): 今天失败 {entry["failed"]} / {entry["runs"]} 次，{last}')
        return lines

    def write(self, file, root):
        """
        Args:
            file (Path): The pack
            root (Path): The folder of APC

        Returns:
            list[str]: Names of the files in it
        """
        name = self.config.config_name
        with zipfile.ZipFile(file, 'w', compression=zipfile.ZIP_DEFLATED) as pack:
            info = [f'{k}: {v}' for k, v in self.environment().items()]
            info += ['', '最近的问题 / Recent problems'] + (self.summary() or ['-'])
            info += ['', '改过的设置 / Changed settings']
            for key, value in self.changed_settings().items():
                task, group, arg = key.split('.')
                label = value if isinstance(value, list) else option_name(group, arg, value)
                info.append(f'{task_name(task)} · {setting_name(group, arg)}: {label} ({key} = {value})')
            pack.writestr('info.txt', self.clean('\n'.join(info).encode()))

            for source in sorted((root / 'log/error').glob(f'*_{name}.zip'))[-ERROR_ZIPS:]:
                try:
                    self._add_error(pack, source)
                except (OSError, zipfile.BadZipFile) as e:
                    logger.warning(f'{source.name} is left out: {type(e).__name__}')
            logs = sorted((root / 'log').glob(f'*_{name}.txt'))
            if logs:
                with open(logs[-1], 'rb') as f:
                    size = f.seek(0, io.SEEK_END)
                    f.seek(max(size - LOG_BYTES, 0))
                    data = f.read()
                if size > LOG_BYTES:
                    data = data.partition(b'\n')[2]
                pack.writestr(logs[-1].name, self.clean(data))
            return pack.namelist()

    def _add_error(self, pack, source):
        """The screenshots of an error zip are masked already, its log is cleaned again"""
        with zipfile.ZipFile(source) as error:
            for item in error.infolist():
                if item.is_dir() or '/' in item.filename or '\\' in item.filename:
                    continue
                data = error.read(item)
                target = f'error/{source.stem}/{item.filename}'
                if item.filename.endswith('.txt'):
                    pack.writestr(target, self.clean(data))
                elif item.filename.endswith(('.webp', '.png')):
                    pack.writestr(target, data, compress_type=zipfile.ZIP_STORED)

    def issue_url(self, lang):
        env_text = ' / '.join(str(v) for k, v in self.environment().items() if k in ('System', 'Platform', 'Client'))
        problems = self.summary()[:3]
        fields = {
            'template': text(lang, 'bug_report_cn.yaml', 'bug_report_en.yaml'),
            'device': f'{env_text} / v{apc_version()}',
        }
        if problems:
            fields['others'] = self.clean('\n'.join(problems).encode())
        return f'{ISSUE_URL}?{urlencode(fields)}'

    @alasio_task('FeedbackPack')
    def run(self):
        logger.hr('Feedback pack', level=1)
        lang = notify_lang(self.config)
        root = Path(str(env.PROJECT_ROOT))
        file = root / 'log/feedback' / f'{datetime.now():%Y-%m-%d_%H-%M-%S}_{self.config.config_name}.zip'
        file.parent.mkdir(parents=True, exist_ok=True)
        names = self.write(file, root)
        url = self.issue_url(lang)
        logger.info(f'反馈包已生成：{file}')
        logger.info(f'里面有 {len(names)} 个文件：版本和设置（info.txt）、最近的出错记录、今天的日志。'
                    'UID、密钥和登录信息已去掉，发出前仍请看一眼。没有上传任何东西。')
        logger.info('下一步：打开下面的链接，写清楚做了什么、发生了什么，把这个 zip 拖进去。')
        logger.info(url)
        self.show(file, url)
        return str(file)

    @staticmethod
    def show(file, url):
        """
        On the player's own Windows computer the folder and the form are opened; elsewhere APC often runs on another
        machine than the browser of the player, the log has both.
        """
        if os.name != 'nt' or not getattr(env, 'ELECTRON_PID', None):
            return
        try:
            os.startfile(str(file.parent))
            webbrowser.open(url)
        except Exception as e:
            logger.warning(f'Not opened: {type(e).__name__}')
