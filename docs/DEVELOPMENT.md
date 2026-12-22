# 开发指南

APC 是一个 [Alasio](https://github.com/LmeSzinc/Alasio) Mod，写法沿用 ALAS / SRC：状态循环、页面图、素材按钮、调度器统一处理异常。

## 环境

```bash
uv venv --python 3.13 .venv
# Alasio 用的是 APC 固定提交的构建（带前端和 APC 的补丁），不是 PyPI 上的同版本号发行：
# 从 Release 下载 alasio-*.whl，或者自己构建：python deploy/build_alasio.py --out wheelhouse
uv pip install --python .venv/bin/python wheelhouse/alasio-*.whl
.venv/bin/python deploy/check_alasio.py  # 装的是不是 deploy/alasio.lock + deploy/patches 对应的构建
uv pip install --python .venv/bin/python -r requirements.txt -r requirements-dev.txt
.venv/bin/python gui.py                  # Web 界面，端口见 config/deploy.yaml
.venv/bin/python gui.py --run apc        # 同上，并在后端启动后自动开始调度配置 apc
.venv/bin/python apc.py -t DailyQuest    # 不经 Web 直接跑一个任务，开发调试用
.venv/bin/python -m module.config.gen    # 改了 *.yaml 或 @alasio_task 之后重新生成配置
.venv/bin/python -m pytest               # 截图回放测试
```

游戏要求：官方国服，1280×720 横屏。

## 目录

| 目录 | 内容 |
| --- | --- |
| `module/device` | 设备：连接、截图、点击、应用控制 |
| `module/base` | `ModuleBase`（`appear` / `appear_then_click` / 间隔计时）、素材匹配 |
| `module/ocr` | `Ocr` / `Digit` / `DigitCounter` / `Duration` |
| `module/config/<nav>` | 配置定义：`<nav>.args.yaml`、`<nav>.tasks.yaml` 手写，其余由 `gen` 生成 |
| `tasks/base` | 页面图 `page.py`、路由 `ui.py`、通用弹窗 `popup.py` |
| `tasks/<feature>` | 一个功能一个包，任务入口用 `@alasio_task('TaskName')` 标记 |
| `assets/<feature>` | 素材目录：`asset.py`（生成）+ 模板 `NAME.webp`；整图资源 `~*.webp` 不入库 |
| `collection/<feature>` | 回放测试用的整张截图（已遮 UID） |
| `tests/<feature>` | 回放测试 |
| `dev_tools` | 素材、截图、测试辅助工具 |

## 写任务

一个任务就是一个状态循环：每一帧先判断是否到达目标，再处理该点的按钮，最后处理弹窗。

```python
from alasio.base.scheduler.task_entry import alasio_task
from alasio.logger import logger

from assets.mail.asset import MAIL_CLAIM_ALL, MAIL_EMPTY
from tasks.base.page import page_mail
from tasks.base.ui import UI


class Mail(UI):
    def claim_all(self):
        """
        Pages:
            in: page_mail
            out: page_mail, all attachments claimed
        """
        for _ in self.loop():
            if self.appear(MAIL_EMPTY):
                break
            if self.appear_then_click(MAIL_CLAIM_ALL, interval=3):
                continue
            if self.handle_reward():
                continue

    @alasio_task('Freebies')
    def run(self):
        self.ui_ensure(page_mail)
        self.claim_all()
        self.config.task_delay(server_update=True)
```

约定：

- **不要 `sleep`，不要按固定顺序盲点**。动画、网络延迟、弹窗都靠循环里重新截图判断来消化。
- **每次点击都带 `interval`**，避免游戏还没响应时重复点击。代码算出来的按钮（列表的行、OCR 结果）用 `self.click_interval(X, interval=2)`；手动 `self.device.click(X)` 之后调用 `self.interval_reset(X)`。
- **不保存“做到一半”的状态**。任务随时可能被打断重跑，每次都从屏幕读出现状再决定做什么；领过的奖励、打过的次数由游戏界面自己体现。
- **不自己处理卡死**。循环里没点击超过 60 秒，设备层会抛 `GameStuckError`，调度器重启游戏并重跑任务；同一按钮点太多次抛 `GameTooManyClickError`，处理方式相同。真正无法继续（设置错误、资源不足且用户不允许补充）才 `raise RequestHumanTakeover`。
- **任务结束必须 `task_delay`**，否则调度器会立刻再跑一遍。每日任务用 `self.config.task_delay(server_update=True)`，等体力之类用 `task_delay(minute=...)` 或 `task_delay(target=...)`。
- 函数命名：`handle_*` 做一件事并返回是否点击了；`is_*` 只判断；`ui_*` 负责导航。文档字符串写清 `Pages: in / out`。
- 日志：`logger.hr(title, level=1..3)` 分段，`logger.attr(name, value)` 记录读到的值，`logger.info` 说明为什么点。
- 配置读取是 `self.config.Group.Arg`；写入直接赋值即保存，多个写入用 `with self.config.batch_set():`。
- 需要玩家动手才能继续时抛 `NeedPlayerError(key, detail)`（`module/exception.py`），并在 `module/explain.py` 的 `EXPLAIN` 里给这个 key 写中英文的标题、原因和下一步；调度器停止，日志、通知和报告都用这段文字。
- 要告诉玩家的事走 `module/notify.py` 的 `send(config, event, title, lines)`，`event` 是 `EVENTS` 里有开关的一类；发现特殊奇波用 `notify_special_kibo(...)`（自带去重）。没有选渠道时什么都不发。

## 通用部件

列表、计数器、输入框、世界交互行、配置旁的文件都有现成的部件，写法同 SRC，功能里不要再各写一份：

| 场景 | 用法 | SRC / ALAS |
| --- | --- | --- |
| 有滚动条的列表 | `Scroll(条的区域, color=(255, 255, 255), drag_area=列表)`：`set_top(main)`、`next_page(main)`、`at_bottom(main)`。条只是指示条、拖不动时给 `drag_area`，拖列表本身（反方向，按条与列表的比例） | `module/ui/scroll.py` |
| 没有滚动条的列表、格子、横条 | `DragList(name, area, direction='down', drag_vector=, drag_area=)`：`drag(main)` 拖一次、等停稳、返回是否动了（到头为 False）；`insight(main, find)` 一直拖到 `find()` 返回结果，到头返回 None；`drag_to_start(main)` | `module/ui/draggable_list.py` |
| 加减计数器 | `self.ui_ensure_index(目标, letter=Digit(...), next_button=加, prev_button=减)`，一次点够差值再读；到不了（数量上限）返回 False | `tasks/base/ui.py` `ui_ensure_index` |
| 要用键盘的大数量 | `self.ui_input_number(数量, button=输入框, letter=Digit(...))`，经 `self.device.input_text()`；功能里不写 `adb_shell('input ...')` | ALAS `module/device/input.py` |
| OCR 文字对应关键字 | `Ocr(...).matched_ocr(image, 关键字类, candidates=...)`，结果有 `.matched_keyword`、`.button`；误读写进子类的 `OCR_REPLACE` / `OCR_MATCH`，注释写原始误读 | `module/ocr/ocr.py` |
| 世界 HUD 的交互行 | 继承 `WorldInteract`：`interact_row(WorldInteraction_1011)` 返回行或 None，`interact_until_gone(WorldInteraction_31)` 点到行消失；关键字是游戏 world_interact 表的 `WorldInteraction`，`{0}`（填入的名字）和 HUD 上另写的文字（宝箱）在 `tasks/map/interact.py` 里对上 | `tasks/combat/interact.py` |
| 配置旁的 JSON 文件 | `ConfigFile(self.config, 'teleports')`：`load()`（没有文件时警告并返回 `{}`）、`save(dict)`（带版本、原子写） | ALAS stored args |

松手后会吸附到整行的列表（活动列表就是）：比半行短的拖动会弹回原处，`Scroll` 默认的 `drag_threshold = 0.05`
到不了两行之间的位置，反复小拖动直到 `GameTooManyClickError`（2026-12-03 实机）。给它一个子类，把 `drag_threshold`
设到一行在进度里占的比例以上（行高 ÷ (列表总长 − 可视高度)，各页签取最大），中间位置停在最近的一行，到顶 / 到底仍要真到头，
例子是 `tasks/daily/activity.py` 的 `ActivityScroll`（一行占 0.14 / 0.19，取 0.2）。`tests/sim.py` 的
`SimList(snap=True, click_limit=12)` 按实机的方式吸附，用它测这种列表。

多帧的循环（点了再读、拖了再看）用 `tests/sim.py` 的 `SimDevice` 测：屏幕由 `render()` 按点击和拖动后的状态画出；
`clock` 夹具让时间变假，Timer 不用真等。

## 页面与路由

`tasks/base/page.py` 定义页面图：

```python
page_mail = Page(MAIL_CHECK)                       # 只在该页面出现的素材
page_menu.link(MENU_GOTO_MAIL, destination=page_mail)
page_mail.link(MENU_CLOSE, destination=page_menu)
```

任务里只需要 `self.ui_ensure(page_mail)`：先识别当前页面，再沿页面图走到目标。
任何页面都可能出现的弹窗放进 `UI.ui_additional()`，路由过程会自动处理。
未知页面只要右上角有通用的 X（`MENU_CLOSE`），路由会逐层关闭直到回到已知页面。
路由 6 秒没有认出页面、也没有点击时，`tasks/base/rescue.py` 每 2 秒试一步：弹窗的 X、「取消」、页面的 X、返回箭头、「点击…关闭 / 继续」、最后是返回键，
绝不确认。星结模式和新奇波展示页不碰。不允许离开的画面用 `with self.rescue_off():` 包起来。

## 素材

素材目录用 Alasio 的格式，由命令行工具维护（与 Web 素材管理器是同一份文件）：

```bash
# 从一张 1280x720 截图上裁一个素材
python -m dev_tools.asset add assets/mail MAIL_CLAIM_ALL --source shot.png --area 1040,640,1180,680
# 同一个素材的第二种外观（动画帧、不同状态）
python -m dev_tools.asset add assets/mail MAIL_CLAIM_ALL --source shot2.png --area 1040,640,1180,680 --append
# 批量：见 dev_tools/asset.py 开头的说明
python -m dev_tools.asset batch spec.yaml
# 素材在一批截图上的命中情况，检查误识别
python -m dev_tools.match_matrix assets/mail --images collection
# 看清楚要裁哪里
python -m dev_tools.crop sheet out.png shot.png:1000,620,1220,700 --scale 3
python -m dev_tools.crop bbox shot.png:1000,620,1220,700 --thr 200
```

选素材的原则：

- 选**只在目标状态出现**、不随数值和动画变化的小区域：标题文字、固定图标、按钮上的字。避开红点、数字、头像、UID。
- `area` 是模板在截图上的位置；`search` 是搜索范围（默认 `area` 外扩 20 像素，会移动的元素才需要加大）；`button` 是点击范围（默认同 `area`，按钮比文字大时单独指定）。
- 默认匹配方式是“亮度模板 + 平均颜色”，适合不透明的 2D 界面。
- 压在 3D 场景上的半透明图标和文字（世界 HUD、主菜单、标题页）用 `--match match_template_luma`，只比形状不比颜色。
- 同一按钮有可点 / 不可点两种颜色、需要区分时用默认方式；只关心“这个按钮在不在”时用 `match_template_luma`。
- 模板尽量小而有特征，相似度默认 0.85；确实需要再调 `--similarity`。
- 压在 3D 场景上的**纯白图标**（返回箭头等），背景会随地点和昼夜变化，带背景的模板会失配：
  代码里用 `self.match_white(ASSET)`，只比较白色字形的形状。模板要从深色背景的截图上裁。

### 多服务器 / 多语言素材（国服 `cn`、日服 `jp`）

服务器由包名决定（`module/config/server.py`），服务器决定游戏语言（`module/base/lang.py` 的 `game_lang()`，设备创建时就设好，
`Button` 只加载共用模板 `''` 和当前语言的模板）。游戏自己的字用 `Template(lang='jp')`，文件名 `NAME.jp.webp`，一个 Asset 里
中日两套并存，互不匹配。代码里写死的中文界面词用 `module/base/words.has_word(text, '限购')`，词表 `words_jp.json`。

裁日服模板的规则：

1. **能用图标就不用文字。** 页面标题左边的图标、按钮上的图形、关闭 X 与语言无关，一个共用模板（`lang=''`）两个服务器都认；
   国服的文字模板对应的页面，日服优先用同页的图标，同一个页面在不同背景下（3D 场景、半透明标题栏、深浅不一的插画）文字模板会失配，图标稳得多。
2. **文字模板不能照搬国服的坐标。** 日文比中文宽，按国服的框裁会截断（`ショ`、`クエ`、`バッ`）。先在日服截图上用 OCR 找国服框附近的文字框
   （`jp_cut.py`），用这个框当 `area`。只裁固定的字：带数字的（`注文上限：1/15`）只裁数字前的部分；
   一个框里有几个标签（底部菜单一排字）就分别裁，不要整行。
3. **状态相关的素材要在对应状态下裁。** 选中态页签、开关的开/关、可领取/已领取的按钮，必须从那个状态的截图裁；从未选中的页签裁
   「…_ON」模板会永远匹配不上。
4. **不要从出错保存的帧上裁。** 出错帧里 UID、昵称、部分区域被涂成黑块，黑块进了模板会让匹配失真。现场用 `adb screencap` 采
   原图（只放私有目录，不入库），页面的原图保留在 `collection/` 之外。
5. **每个日服模板要验证两件事：** 日服模式下命中它所在页面的截图，国服模式下不命中；一批页面截图上每页只命中自己（不串页）。
6. **语言要在创建设备时确定。** 太晚确定会让之前的所有识别都按错的语言跑（试跑时就因此连主菜单都认不出）。
7. **日服商店是真钱标价（¥650）。** 防误点的词（充值/购买/支付）接好日文版、并确认不会点到付费项之前，商店类任务不在日服开启。
8. **日文比国文宽，模板别比它继承的搜索区大。** 日服模板的 `area` 若比资产继承来的 `search` 还大，永远匹配不上（相似度 0）；这种模板要自己写 `search=`。`tests/base/test_lang.py` 会检查。
9. **点击区域跟着模板走。** 日服模板在别处匹配时，资产的 `button` 会整体平移；位置会变的按钮（订单「納品」这类）要在日服模板上显式写 `button=`。

流程与工具（都在 `/root/apc-work/tools`，不入库）：先 `jp_survey.py` 沿页面图把每个页面采一遍，`jp_recut.py` / `jp_recut2.py`
按「国服截图库里这个模板命中过的页面」找到对应日服截图并提出日服文字框，看并排对比图后用 `jp_apply.py` 批量写入，
`jp_cut.py` 单个补，`jp_sweep.sh` 逐个任务试跑，卡住的那一帧就是下一个要补的模板。

道具图标不用裁素材。游戏数据里导出了全部用到的道具图标（见 [DATA.md](DATA.md)），直接拿来在屏幕上找：

```python
from tasks.item.icon import SCALE_HOME_STRIP, ItemIcon, item_find
from tasks.item.keywords import Item

icons = [ItemIcon(Item.find(i)) for i in (310001, 310006)]      # 金麦种子、玉米种子
found = item_find(self.device.image, icons, area=SEED_STRIP, scale=SCALE_HOME_STRIP)
if icons[0] in found:
    self.device.click(found[icons[0]])
```

- `scale` 是屏幕像素与贴图原始像素之比，同一种格子是固定值（背包 `SCALE_BAG`，家园的种子 / 食物栏 `SCALE_HOME_STRIP`），新的格子量一次即可。
- 同一类图标互相很像（种子都是“布袋 + 作物”），查找时把该页面可能出现的同类图标一起传给 `item_find`，由它取最像的；只差品质的道具共用一张图，图标分不出品质。

## OCR（对标 SRC / ALAS 严禁滥用）

对标 `StarRailCopilot` / `AzurLaneAutoScript`：**固定 2D UI 永远优先裁 `.webp` 模板（`Asset` / `Template`，~0.15 ms），严禁拿 `Ocr` 当模板用（单次 60~2000 ms）**。项目在 `collection/` 与实机截图库中沉淀了完整 1280×720 原始截图，看到固定标题、按钮、角标、页签、弹窗时，第一步是用 `python -m dev_tools.asset` 裁模板并跑 `python -m dev_tools.match_matrix` 验证零误判，而不是写 `Ocr`。

| 识别对象 | 正确做法 | 禁止做法 |
| --- | --- | --- |
| 页面标题、页签选中态、固定文字按钮（`开始对决`、`卸下`、`重新挑战`、`挑战目标`）、地图大陆标题、固定弹窗 | `python -m dev_tools.asset` 生成 `.webp` 模板，用 `self.appear(...)` / `self.appear_then_click(...)`（半透明 3D 叠层用 `match_template_luma`，纯白图标用 `self.match_white(...)`） | 用 `Ocr` 读按钮/标题文字做 `in text` 判断 |
| 确认框里的账号安全防呆词（如是否含 `秘虹晶` / `购买`） | **先** `if self.appear(POPUP_CONFIRM):` 模板命中确认框存在（0.15 ms），**命中后**再对弹窗正文小框做一次 `Ocr` | 每帧无门槛直接跑 `Ocr` 或整屏 `detect_and_ocr` |
| 动态数字、比例、倒计时（`47/300`、`65%`、`01:20`、价格、等级） | `Digit` / `DigitCounter` / `Duration` / `PriceOcr` 紧贴数字区域单行读取 | 框进整块面板用 `detect_and_ocr` |
| 滚动列表动态条目、大世界动态交互名、动态道具/角色/奇波名称 | `Ocr(紧缩区域, name='OCR_XXX').ocr_single_line(image)` 或 `matched_ocr(image, 关键字类)`；误读写进子类 `after_process` 并注明原始误读 | 在 `for _ in self.loop():` 内临时 `Ocr((x1, y1, x2, y2))` 或整屏 `Ocr((0, 0, 1280, 720))` |

CI 静态门禁（`ruff check .` + `python dev_tools/check_apc.py` + `tests/base/test_static_guards.py`）自动强制检查以下 7 条规则：

1. **页面图与路由零 OCR**：`tasks/base/page.py` 与 `tasks/base/ui.py` 禁止实例化任何 `Ocr` / `Digit` / `DigitCounter`；`tasks/` 禁止直接 import 底层 OCR 引擎（Ruff `TID251`）。
2. **全局弹窗热路径冻结**：`tasks/base/popup.py`（`ui_additional` 每帧执行）冻结 `POPUP_OCR_ALLOWLIST`，禁止新增任何 `Ocr`，新弹窗/角标一律裁 `Asset` 模板。
3. **单框面积预算上限**：`1280×720` 下单个 `Ocr` 框面积不得超过 `420,000 px`（屏幕的 45%），且禁止动态整屏 `Ocr((0, 0, w, h))`（大地图 2D 浮动地名画布等极少数白名单除外），彻底杜绝整屏 `detect_and_ocr` 卡顿。
4. **强制命名可观测性**：`tasks/` 中所有 `Ocr` / `Digit` / `DigitCounter` / `Duration` 必须显式传入 `name='OCR_...'`，确保日志输出 `[OCR_NAME 0.058s]` 耗时以便性能审计。
5. **禁止函数/循环内硬编码框**：固定坐标 `Ocr((x1, y1, x2, y2), ...)` 必须提升为模块顶层常量，禁止在方法体或 `self.loop()` 循环内重复构造。
6. **屏幕文字不得只和国服词比较**：`'铲除' in text` 在日服永远不成立。用 `module/base/words.py` 的 `has_word` / `has_any_word` / `word_pattern`（日文词在 `words_jp.json`）或关键字类。现存的位置列在 `dev_tools/cn_text_baseline.txt`，只能减少：改好一处就删掉那一行；确实只有国服才有的文字在行尾写 `# cn-only: 原因`。单独运行：`python -m dev_tools.check_cn_text`。
7. **不留合并冲突标记**：任何已跟踪的文本文件（包括文档）里有以 `<<<<<<< ` 或 `>>>>>>> ` 开头的行就报错。

## 不存在的字段

CI 的 `Unknown fields` 任务用固定版本的 pyright 找出对关键字、dataclass、NamedTuple 和配置组读写不存在字段的代码（v0.4.11 因此在第一次售卖时停止），见 `dev_tools/check_fields.py`。
全部扫描在本机较慢，可以只看改动的文件（需要 Node）：`python -m dev_tools.check_fields tasks/home/sale.py`。新的关键字类不要再写 `instances`，否则类型会丢失，检查会报错。

## 效率

能跑通不算写完。实机跑过之后看一遍日志，时间花在哪一步，先改最慢的那一步。

- **等状态，不等时间。** 点完等下一个画面出现，不固定等几秒。`wait_until_stable` 经常超时，说明画面里有一直在动的东西，要换判断方法，不是加长时间。
- **同一个值只读一次。** 画面停稳后读一遍，记下来用；列表翻一遍就记住位置，不要每步从头再翻。
- **不影响选择的不读。** 能用模板或颜色判断的不用 OCR，一定要读的几个小框尽量在同一张截图上读完。
- **过场、对话、结算先找跳过**，没有跳过才点画面。
- **同一个按钮连点两三次**，说明第一次没点上或者判断慢了，查清楚再改。
- **算清楚值不值得再来一趟。** 小批量的活攒到一起做，下次运行时间按做完的时间排，不要几分钟回来看一次。
- 先保证选得对，再求快。

## Timer API 门禁

提交前运行 `python dev_tools/check_apc.py`，检查 `tasks/` 和 `module/` 中能确定类型的 Timer 调用。
门禁读取当前安装的 Alasio `Timer` 公开方法，支持导入别名、完整模块路径、链式构造、局部绑定、明确的自身字段和 Timer 注解，
包括 `Optional[Timer]`、`Annotated[Timer, ...]`、`Timer | None`。默认参数、装饰器、注解和类定义表达式里的调用也会检查。
例如 `Timer(1).start().current()` 会报错；读取经过秒数应使用 `current_time()`。

这是保守的静态检查，不是完整类型检查器：分支混合 Timer 与其他未知类型时放行，`Timer | Other` 同样不推断为 Timer；
跨模块返回值、继承关系、动态属性和未知工厂返回类型不在推断范围内。合法的 `AbyssRotation.current()` 不受影响。
门禁不能代替运行时回归测试；对应测试在 `tests/base/test_timer_api_guard.py` 和 `tests/explore/test_collectibles_timer.py`。

## 测试

```bash
# 把一张截图放进 collection（自动遮 UID，其他隐私区域用 --mask）
python -m dev_tools.collect /path/to/shot.png mail/list_claimable --mask 120,45,390,82
```

```python
from alasio.testing.screenshot import image
from tasks.freebies.mail import Mail

class TestMail:
    @image('mail/list_claimable.webp')
    def test_claimable(self, main: Mail):
        assert main.appear(MAIL_CLAIM_ALL)
```

测试里的模块跑在离线设备上：`device.image` 就是那张截图，`device.click()` 只记录不执行，`device.screenshot()` 会报错。
每个页面识别、每个 OCR 读数、每个“该点哪个按钮”的判断都应有对应截图的测试；收录截图前确认不含 UID、昵称等信息。

## 配置

每个 nav 一个目录 `module/config/<nav>/`，手写两份 yaml 后运行 `python -m module.config.gen`：

- `<nav>.args.yaml`：配置组和参数（类型、默认值、选项、范围）。
- `<nav>.tasks.yaml`：任务绑定哪些组、界面上怎么分卡片。调度任务需要 `Scheduler` 组，并出现在 `_index/mod_entry.yaml` 的 `scheduler_priority` 里。
- 界面文字在生成的 `<nav>_i18n.json`（`name` / `help` / `option_i18n`）、`_index/nav.index.json`、`_index/queue.index.json` 里填写，重新生成不会丢。
- 资源面板的数值是 `dashboard` nav 里 `parent: Dashboard*` 的组，任务里 `self.config.Stamina.set(120)` 写入。

## 发布与更新

发布：改 `deploy/VERSION`，提交后推送标签 `v<版本号>`。`Release` 工作流依次构建 Alasio、更新包和四个平台的
安装包，安装包都通过冒烟测试后把更新包推到 `packs` 分支，并建草稿 Release。更新包推上去就生效（草稿未发布也一样），
预发布版本号也会推给所有安装。

应用内更新是 Alasio 的 pack 更新，不走 git：

- 更新源是 `module/config/_index/mod_entry.yaml` 的 `Update.mirrors`，即 `packs` 分支经
  raw.githubusercontent.com 的地址（以 `/packrepo` 结尾）。客户端用 Range 请求读 `packrepo/latest.pack`、
  `packrepo/<版本>/full.pack`、`packrepo/<新>/update_<旧>.pack`，依赖读同级的 `packdep/<名字>/`。
  `packs` 分支每次发布被换成一个孤立提交，只有当前这一套包。
- 版本号是“发布线”上的提交：`deploy/build_packs.py` 把每个发布标签做成一个提交，树是安装包里的 mod 文件
  （不含 `tests/`、`collection/`、`deploy/` 等，规则在 `deploy/assemble.py`；`deploy/VERSION` 从 0.4.15 起包含在内，运行中的 APC 靠它知道自己的版本），作者和时间取自标签，同一个标签每次
  得到同一个版本号。最近 10 个发布有到最新版的增量包，更老的从完整包重建。
- 通道只更新 mod 文件和 `pack_deps`（alasio、msgspecerror）。alasio 是 APC 自己构建的 wheel：构建时放进 pack
  server 的缓存，代替 PyPI 上的同版本号发行，产物逐文件与 wheel 比对；补丁变了而版本号没变，客户端按新的索引
  校验并替换文件。`requirements.txt` 里其他依赖变了，通过更新升级的安装里仍是旧包，这种发布要让用户下载新安装包
  （构建时会警告）。
- 安装包里的 mod 文件和 `.pack/` 账本来自同一次构建（`assemble.py --release-tree`），装好就是对应的发布版本；
  打包时不要改受管的文件（例如 `config/deploy.template.yaml`），否则首次启动会被还原。
- **开发用的检出**在 `config/deploy.yaml` 设 `Update: AutoUpdate: false`。否则后端每次启动和每天 03:50 都会把已跟踪的
  文件校验成最新的发布版本，未提交和未发布的改动会被覆盖。

手动发布更新包（工作流用不了时），在要发布的标签上：

```bash
# wheel -> deploy/.build/wheelhouse，构建用的 Alasio 检出 -> deploy/.build/alasio（pack server 从检出运行）
python deploy/build_alasio.py
uv venv /tmp/pack --python 3.13
uv pip install --python /tmp/pack "alasio[pack,backend] @ file://$PWD/deploy/.build/wheelhouse/alasio-2.0.7-py3-none-any.whl" -c requirements.txt
/tmp/pack/bin/python deploy/build_packs.py    # 输出 deploy/.build/packs：site/、release-tree.tar、channel.json
# 本地看一眼：把 site/ 的内容放进 <目录>/pack/，python -m alasio.deploy_dev.pack_server.serve --root <目录>
cd deploy/.build/packs/site && git init -q -b packs && git add -A && git commit -qm "Update packs v<版本号>"
git push -f https://github.com/X-Zero-L/AzurPromiliaCopilot.git packs
```

第二个更新源（国内）：把同一份 `site/` 传到能对 Range 请求回 206 的静态存储（jsDelivr 不行），`latest.pack` 和
`manifest.json` 最后传；腾讯云 COS 可以直接用 pack server 自带的发布（`build_packs.py` 写的配置里加 `Publish` 段，
见 `alasio/deploy_dev/pack_server/model.py`，密钥走环境变量），它会先传包、最后换 `latest.pack`，旧版本的包保留一段时间。
然后在 `Update.mirrors` 里加一组，各组并行探测，客户端记住先响应的那个。`mod_entry.yaml` 会被 `gen` 重写，不能留注释，
工作流里上传步骤的位置见 `release.yml` 的 `publish-packs` 末尾。

```yaml
  mirrors:
    global:
      github: https://raw.githubusercontent.com/X-Zero-L/AzurPromiliaCopilot/refs/heads/packs/packrepo
    cn:
      <名字>: https://<国内地址>/packrepo
```

## 提交前

```bash
python -m module.config.gen && git diff --exit-code module/config   # 生成物与定义一致（先检查 alasio 构建是否过期）
ruff check .
python dev_tools/check_apc.py
python -m pytest
```
