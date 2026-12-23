"""
What a stop or a pause means to the player: a title, the likely cause and the next step, in Chinese and English. Used by
the log, the push messages and the daily report.

    explain('no_device').title('zh-CN')     # 没找到模拟器
    explain(error).step('en-US')            # an exception, or the reason of a PauseEntry

Every reason has an entry: NeedPlayerError.key, module.pause.REASONS and the ends of the scheduler below. A reason
without one gets the general text (tests/test_explain.py names it).
"""
from dataclasses import dataclass, replace
from typing import Tuple

from module.exception import NeedPlayerError, RequestHumanTakeover
from module.pause import reason_of
from module.update import newer_version

LANGS = ('zh-CN', 'en-US')
# A stop the player gets no closer reason for
GENERAL = 'exception'
FEEDBACK = ('还会发生的话，在「实用工具 → 生成反馈包」里打包日志，发到 GitHub issue',
            'If it happens again, pack the logs with Tools > Feedback Pack and post them in a GitHub issue')


@dataclass(frozen=True)
class Explanation:
    key: str
    titles: Tuple[str, str]
    causes: Tuple[str, str]
    steps: Tuple[str, str]

    @staticmethod
    def _text(texts, lang):
        return texts[LANGS.index(lang) if lang in LANGS else 0]

    def title(self, lang=LANGS[0]):
        return self._text(self.titles, lang)

    def cause(self, lang=LANGS[0]):
        return self._text(self.causes, lang)

    def step(self, lang=LANGS[0]):
        return self._text(self.steps, lang)


def _table(rows):
    return {key: Explanation(key, *texts) for key, texts in rows.items()}


EXPLAIN = _table({
    # The device
    'no_device': (
        ('没找到模拟器', 'No emulator found'),
        ('模拟器没有启动，或者没有打开 ADB', 'The emulator is not running, or its ADB is off'),
        ('启动模拟器后再点启动；还是找不到就在「APC 设置 → 模拟器设置」填写地址，例如 127.0.0.1:16384',
         'Start the emulator, then start APC again; if it is still not found, enter its address under APC Settings > '
         'Emulator Settings, e.g. 127.0.0.1:16384'),
    ),
    'several_devices': (
        ('找到多个模拟器', 'Several emulators found'),
        ('同时开着几个模拟器，APC 不知道用哪一个',
         'More than one emulator is running and APC does not know which to use'),
        ('关掉多余的模拟器，或者在「APC 设置 → 模拟器设置」填写要用的那个的地址',
         'Close the others, or enter the address of the right one under APC Settings > Emulator Settings'),
    ),
    'bad_serial': (
        ('模拟器地址写法不对', 'The emulator address is not valid'),
        ('地址要写成「IP:端口」', 'The address has to be host:port'),
        ('在「APC 设置 → 模拟器设置」改成 auto，或者改成 127.0.0.1:16384 这样的写法',
         'Set it to auto under APC Settings > Emulator Settings, or to something like 127.0.0.1:16384'),
    ),
    'adb_rejected': (
        ('设备拒绝了 ADB 连接', 'The device refused the ADB connection'),
        ('设备上还没有允许这台电脑调试', 'USB debugging of this computer was not allowed on the device'),
        ('看设备屏幕，在「允许 USB 调试」弹窗里点允许，然后重新启动 APC',
         'Allow USB debugging in the dialog on the device, then start APC again'),
    ),
    'device_not_running': (
        ('模拟器没有回应', 'The emulator does not answer'),
        ('模拟器关掉了、卡住了，或者 ADB 断开了', 'It was closed, it hangs, or ADB lost the connection'),
        ('看一眼模拟器，卡住就重启它；APC 会自己再试',
         'Have a look at the emulator and restart it if it hangs; APC tries again'),
    ),
    'resolution': (
        ('分辨率不对', 'Wrong resolution'),
        ('APC 只认识 1280×720 的画面', 'APC only knows a screen of 1280x720'),
        ('在模拟器设置里把分辨率改成 1280×720（横屏），重启模拟器后再启动 APC',
         'Set the emulator to 1280x720 (landscape), restart it, then start APC again'),
    ),
    'no_touch': (
        ('没法点击设备', 'The device can not be touched'),
        ('触控程序 MaaTouch 在这台设备上启动不了', 'The touch helper MaaTouch does not start on this device'),
        ('重启模拟器再试；还不行就换一个模拟器版本，或者反馈你的模拟器型号',
         'Restart the emulator; if that does not help, try another version of it, or report which one you use'),
    ),
    # The client
    'no_client': (
        ('没找到游戏', 'The game is not installed'),
        ('这台设备上没有安装蓝色星原，或者装的渠道 APC 不认识',
         'Azur Promilia is not on this device, or it is a client APC does not know'),
        ('安装游戏后再启动；渠道服在「APC 设置 → 游戏设置」把包名选成自定义，再填写包名',
         'Install the game; for another client choose Custom as package name under APC Settings > Game Settings and '
         'enter it'),
    ),
    'several_clients': (
        ('装了多个渠道的游戏', 'Several game clients are installed'),
        ('官服、B 服等装在同一台设备上，APC 不知道用哪一个',
         'Clients of several channels are on this device and APC does not know which to use'),
        ('在「APC 设置 → 游戏设置」选择要用的渠道', 'Choose the client under APC Settings > Game Settings'),
    ),
    'no_custom_package': (
        ('没有填写自定义包名', 'The custom package name is empty'),
        ('包名选了自定义，但没有填写', 'The package name is set to Custom, but none was entered'),
        ('在「APC 设置 → 游戏设置」填写包名，或者改回自动',
         'Enter it under APC Settings > Game Settings, or go back to auto'),
    ),
    'game_not_running': (
        ('游戏没有在运行', 'The game is not running'),
        ('游戏闪退、被关掉，或者掉线了', 'It crashed, was closed, or lost the connection'),
        ('不用处理，APC 会重新启动游戏；一直起不来就看一眼设备和网络',
         'Nothing to do, APC starts it again; if it never comes up, check the device and the network'),
    ),
    'game_bug': (
        ('游戏出错了', 'The game has an error'),
        ('游戏客户端自己出了问题', 'The fault is in the game client'),
        ('不用处理，APC 会重启游戏后再试', 'Nothing to do, APC restarts the game and tries again'),
    ),
    'maintenance': (
        ('游戏正在维护', 'The game is under maintenance'),
        ('服务器维护中，暂时进不去', 'The servers are down for maintenance'),
        ('不用处理，维护结束后 APC 自己继续，并去领维护补偿',
         'Nothing to do, APC goes on after the maintenance and claims the compensation'),
    ),
    'game_update': (
        ('游戏客户端需要更新', 'The game client needs an update'),
        ('游戏提示有新版本，重启后仍然进不去', 'The game asks for a new version and a restart does not bring it'),
        ('在设备上把游戏更新到最新版本（应用商店、模拟器游戏中心或官网），APC 会自动再试；云游戏由平台更新，等待即可',
         'Update the game on the device (app store, game center of the emulator or website), APC tries again by '
         'itself. The cloud game is updated by its platform, just wait'),
    ),
    'other_device': (
        ('账号在别的设备上登录了', 'The account is in use on another device'),
        ('你在手机或别的设备上打开了游戏，这边下线了。APC 先等着，不会马上登录回来把你挤下线',
         'You opened the game on your phone or another device and this one was logged out. APC waits, it does not '
         'throw you out by logging in at once'),
        ('放心玩，到时间 APC 自己登录回来，那时别的设备会下线。想让它马上回来，停止后重新启动 APC；等多久、'
         '要不要自己回来在「APC 设置 → 出错处理」里选。如果不是你本人登录的，请尽快改密码',
         'Play on, APC logs in again when the time is up, and the other device is logged out then. Stop and start APC '
         'to have it back at once. How long it waits, and if it comes back at all, is set under APC Settings > Error '
         'Handling. If it was not you, change your password soon'),
    ),
    'other_device_stop': (
        ('账号在别的设备上登录了', 'The account is in use on another device'),
        ('你在手机或别的设备上打开了游戏，这边下线了。按你的设置，APC 停下来等你启动',
         'You opened the game on your phone or another device and this one was logged out. By your settings APC '
         'stopped until you start it'),
        ('玩完以后启动 APC，它会登录回来，那时别的设备会下线。如果不是你本人登录的，请尽快改密码',
         'Start APC when you are done, it logs in again and the other device is logged out. If it was not you, change '
         'your password soon'),
    ),
    'client_check': (
        ('游戏报告客户端行为异常', 'The game reported the client'),
        ('游戏提示检测到客户端行为异常并断开了连接，APC 已停止，没有重启游戏，也不会重试',
         'The game says it detected abnormal behaviour of the client and closed the connection. APC stopped, it did '
         'not restart the game and does not try again'),
        ('先自己打开游戏，看看账号和公告有没有异常，再决定要不要启动 APC；当时的画面在 log/client_check',
         'Open the game yourself first and look at your account and the notices, then decide whether to start APC '
         'again. The screenshot is in log/client_check'),
    ),
    'account_banned': (
        ('游戏提示账号被封禁', 'The game says the account is banned'),
        ('登录时游戏提示账号已被封禁，APC 已停止，不会重试',
         'The game says at the login that the account is banned. APC stopped and does not try again'),
        ('自己打开游戏查看封禁时间和理由，有疑问请联系游戏客服',
         'Open the game yourself to see the time and the reason of the ban, and ask the customer service of the game'),
    ),
    # Accounts
    'game_login': (
        ('游戏需要你登录', 'The game needs you to log in'),
        ('渠道账号没有登录，或者登录过期了', 'The channel account is not logged in, or the login expired'),
        ('在设备上手动登录一次游戏，然后重新启动 APC', 'Log in to the game by hand once, then start APC again'),
    ),
    'real_name': (
        ('游戏要求实名认证', 'The game asks for real-name verification'),
        ('渠道弹出了实名认证，只能由你本人完成', 'The channel shows a verification that only you can do'),
        ('在设备上完成认证，然后重新启动 APC', 'Finish it on the device, then start APC again'),
    ),
    'system_question': (
        ('系统弹窗挡住了游戏', 'A system window is in front of the game'),
        ('设备在问权限或安装之类的问题，要由你来选，APC 不替你决定',
         'The device asks for a permission or an installation; that is your choice, APC does not make it'),
        ('在设备上选好，然后重新启动 APC', 'Answer it on the device, then start APC again'),
    ),
    'bilibili_login': (
        ('哔哩哔哩没有登录', 'Bilibili is not logged in'),
        ('B 站 App 里没有登录账号，打不开云试玩', 'The Bilibili app has no account, the cloud game can not be opened'),
        ('在设备的哔哩哔哩 App 里登录，然后重新启动 APC',
         'Log in to the Bilibili app on the device, then start APC again'),
    ),
    'no_bilibili': (
        ('没有安装哔哩哔哩 App', 'The Bilibili app is not installed'),
        ('选了 B 站云试玩，但设备上没有哔哩哔哩 App', 'Bilibili cloud is chosen, but the app is not on the device'),
        ('安装哔哩哔哩 App，或者在「APC 设置」改用网页云游戏',
         'Install the app, or switch to the web cloud game under APC Settings'),
    ),
    # The cloud game
    'cloud_login': (
        ('云游戏需要重新登录', 'The cloud game needs a new login'),
        ('云游戏还没有登录，或者登录过期、账号在别处登录了',
         'It was never logged in, the login expired, or the account logged in elsewhere'),
        ('在 APC 的「云游戏登录」里重新登录，然后重新启动',
         'Log in again on the Cloud Login page of APC, then start again'),
    ),
    'cloud_time': (
        ('云游戏时长用完了', 'The cloud game time is used up'),
        ('今天的免费时长已经用完', 'The free time of today is gone'),
        ('等时长刷新，或者自己决定要不要续时长；APC 从不购买时长',
         'Wait until it is refilled, or decide yourself about more time; APC never buys any'),
    ),
    'no_browser': (
        ('没找到浏览器', 'No browser found'),
        ('网页云游戏需要 Chrome、Edge 或其他 Chromium 浏览器',
         'The web cloud game needs Chrome, Edge or another Chromium browser'),
        ('安装 Chrome 或 Edge，或者在「APC 设置 → 云游戏设置」填写浏览器的位置',
         'Install Chrome or Edge, or enter the path of the browser under APC Settings > Cloud Game'),
    ),
    'browser_in_use': (
        ('云游戏浏览器正被另一个 APC 使用', 'Another APC uses the cloud game browser'),
        ('同一个配置开了两个 APC', 'Two APC run with the same config'),
        ('关掉另一个 APC；这一个会自己继续', 'Close the other APC; this one goes on by itself'),
    ),
    # A task
    'stuck': (
        ('卡在一个画面不动了', 'Stuck on one screen'),
        ('画面很久没有变化，常见原因是网络慢、游戏卡住，或者出现了 APC 不认识的弹窗',
         'The screen did not change for long: a slow network, a frozen game, or a popup APC does not know'),
        ('不用马上处理，APC 会重启游戏再试。' + FEEDBACK[0],
         'Nothing to do now, APC restarts the game and tries again. ' + FEEDBACK[1]),
    ),
    'guide_waits': (
        ('游戏的新手引导等你点一下', 'A guide of the game waits for you'),
        ('第一次打开某个功能时，游戏会变暗，只让点它指的那个按钮；'
         '这一步要花东西、卖东西、买东西或开始战斗，或者 APC 点了没反应',
         'On the first visit of a feature the game dims the screen and takes one button only; '
         'this step spends, sells, buys or starts a fight, or did not take the click of APC'),
        ('打开游戏，照引导点完，APC 会自己继续；不想等就在总览里再运行一次这个任务。'
         '也可以在「出错处理 → 新手引导要花东西时」改成用游戏自带的跳过',
         'Open the game and follow the guide to its end, APC goes on by itself; run the task from the overview if you '
         'do not want to wait. Error Handling can also be set to use the skip of the game'),
    ),
    'guide_stop': (
        ('游戏的新手引导一直在等你', 'A guide of the game is still waiting for you'),
        ('重启了几次游戏，每次进去都被引导挡住主界面，这一步只有你能点。APC 停了下来，不再重启游戏',
         'The game was restarted a few times and a guide covers the main screen each time, only you can go on with '
         'it. APC stopped and does not restart the game any more'),
        ('打开游戏，照引导点完，再启动 APC。也可以在「出错处理 → 新手引导要花东西时」改成用游戏自带的跳过',
         'Open the game, follow the guide to its end and start APC again. Error Handling can also be set to use the '
         'skip of the game'),
    ),
    'too_many_click': (
        ('同一个按钮点了很多次没反应', 'A button was clicked many times without effect'),
        ('条件没有满足（例如材料不够），或者按钮位置变了',
         'A condition is not met (e.g. missing items), or the button moved'),
        ('不用马上处理，APC 会重启游戏再试。' + FEEDBACK[0],
         'Nothing to do now, APC restarts the game and tries again. ' + FEEDBACK[1]),
    ),
    'page_unknown': (
        ('遇到了不认识的页面', 'An unknown page'),
        ('可能是新活动、游戏更新后改了界面，或者有没见过的弹窗',
         'A new event, a screen changed by an update, or a popup APC has not seen before'),
        ('看一眼游戏，关掉挡住的弹窗。' + FEEDBACK[0], 'Look at the game and close what is in the way. ' + FEEDBACK[1]),
    ),
    GENERAL: (
        ('APC 出错了', 'APC ran into an error'),
        ('程序里有没处理到的情况', 'Something the program does not handle'),
        ('先更新到最新版。' + FEEDBACK[0], 'Update to the newest version first. ' + FEEDBACK[1]),
    ),
    # The end of the scheduler
    'nothing_works': (
        ('连续几个任务都失败了', 'Several tasks failed in a row'),
        ('问题多半不在某个任务，而在设备、网络或者游戏更新后的界面',
         'The fault is most likely not in a task but in the device, the network, or a game update'),
        ('看一眼游戏能不能正常操作，再重新启动 APC。' + FEEDBACK[0],
         'Check that the game works, then start APC again. ' + FEEDBACK[1]),
    ),
    'no_task': (
        ('没有开启任何任务', 'No task is switched on'),
        ('所有任务都是关闭的', 'Every task is off'),
        ('在左边的页面里开启想要的任务，或者用「实用工具 → 一键方案配置」',
         'Switch on the tasks you want, or use Tools > One-Click Presets'),
    ),
    'need_player': (
        ('需要你处理', 'APC needs you'),
        ('有一步只能由你来做', 'There is a step only you can do'),
        ('看日志最后几行，处理后重新启动 APC', 'Read the last lines of the log, then start APC again'),
    ),
    # Things to do that stop nothing
    'event_shop_plan': (
        ('活动商店今天只买你点名的商品，下面的从明天开始买',
         'Today the event shop buys only the goods you named, what is listed below from tomorrow on'),
        ('活动货币只有一次，花掉就回不来', 'The currency of an event comes once and cannot be returned'),
        ('想换顺序或不买，今天在「商店 → 活动商店」里改',
         'To change the order or keep the points, use Shops > Event Shop today'),
    ),
    'event_shop_locked': (
        ('活动商店里你点名先买的商品还没解锁', 'Goods you want first from the event shop are locked'),
        ('APC 为它留着活动货币，解锁后自动购买；活动只剩两天时不再留',
         'APC keeps the currency for them and buys them once unlocked; in the last two days it keeps nothing'),
        ('在活动里完成下面的条件；不想等的话，在「商店 → 活动商店」的「最先购买的商品」里去掉它',
         'Do what is written below in the event; if you do not want to wait, take them out of "Goods to buy first" in '
         'Shops > Event Shop'),
    ),
    'mine_unstaffed': (
        ('家园有采集建筑没有奇波干活', 'A gathering building at home has no kibo'),
        ('劳作位可能满了，或者没有会这个工种的奇波；空着的时候什么都不产',
         'The labour pool may be full, or nobody in it knows the work; an empty building brings nothing'),
        ('打开「家园 → 劳作管理」，换一只会这个工种的奇波进来；也可以开启「平衡各工种」让 APC 换',
         'Open 家园 > 劳作管理 and put in a kibo that knows the work, or switch on "Balance the work types"'),
    ),
    'kibo_box_full': (
        ('奇波小屋满了', 'The kibo box is full'),
        ('没有空位，星结和孵化都停了', 'There is no room, catching and hatching have stopped'),
        ('腾出一些位置；APC 只清点和加锁，不会自己放生',
         'Make room; APC only counts and locks, it releases nothing by itself'),
    ),
})


# Failures a newer APC may have fixed, and if what the player can do himself is still worth reading then
UPDATE_FIRST = {'stuck': False, 'too_many_click': False, GENERAL: False, 'page_unknown': True, 'nothing_works': True}


def update_first(entry, version):
    """
    Args:
        entry (Explanation):
        version (str): Newer than the running one

    Returns:
        Explanation: Its first step is the update
    """
    first = (f'先更新到 {version} 再试，新版本可能已经修好了。',
             f'Update to {version} and try again, it may be fixed there. ')
    rest = entry.steps if UPDATE_FIRST[entry.key] else FEEDBACK
    return replace(entry, steps=(first[0] + rest[0], first[1] + rest[1]))


def explain(reason):
    """
    Args:
        reason (str | BaseException | None): A key of EXPLAIN, or the exception behind a stop

    Returns:
        Explanation: The general one for a reason that has none
    """
    if isinstance(reason, NeedPlayerError):
        reason = reason.key if reason.key in EXPLAIN else 'need_player'
    elif isinstance(reason, RequestHumanTakeover):
        reason = 'no_task' if 'No task waiting' in str(reason) else 'need_player'
    elif isinstance(reason, BaseException):
        reason = reason_of(reason)
    entry = EXPLAIN.get(reason) or EXPLAIN[GENERAL]
    version = newer_version() if entry.key in UPDATE_FIRST else ''
    return update_first(entry, version) if version else entry
