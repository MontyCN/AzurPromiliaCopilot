# 游戏数据（关键字）

APC 的关卡名、任务名、道具名、地图与传送点、图标模板来自游戏自身的配置表，做法同 SRC 的 `keyword_extract`：离线解包 → 生成 Python 关键字模块 → 提交进仓库。运行时只 import 生成的模块，**不依赖数据仓库**。

## 数据来源

- 数据来自 [AzurPromiliaData](https://github.com/X-Zero-L/AzurPromiliaData)：从官方客户端解出的配置表和文本，`apc/` 目录是 APC 用的整理数据（关卡、任务、道具、配方、道具图标，以及大世界的地图、区域、标记点、摆放物、采集物、首领、奇波和地图贴图）。解包工具不公开。
- 国服客户端 1.0.1（资源 35614636，2026-12-20 更新）只有简体中文。`jp` 来自官方日服 Android 客户端（1.0.0，资源 3538220 / 35381905，12-18 更新）：两区 2265 张表结构相同，APC 用到的表行 ID 全部对齐，日语按“表结构相同 + 行 ID 相同”合并，不按位置猜。`cn` 始终以国服为准。两区都没有英文，`en` 为空字符串（`text('en-US')` 回落到中文）。
- 生成物头部写明数据版本，例如 `# Data: client 1.0.1, resources 2868078.35614636.35614636.35614636.35614636`（static.default.raw_base.raw_nostreaming.raw_streaming）；日文另起一行，没有 APK 的客户端没有 static。
- 已与实机截图文字逐字核对：日常委托 3/3、危机讨伐 8/8、往厄残影 1/1、日/周活跃 20/20（目标值、积分一致）、游记任务 8/8（经验一致）、生产建筑 3/3、订单标题 11/11。

## 游戏更新后重新生成

AzurPromiliaData 在游戏更新后更新数据，拉取后在 APC 里重新生成：

```bash
git -C /path/to/AzurPromiliaData pull
python -m dev_tools.keyword_extract --data /path/to/AzurPromiliaData/apc   # 或 APC_DATA=...
python -m dev_tools.keyword_extract --data ... --check   # 生成物与数据一致时退出码 0
python -m dev_tools.words_extract --data /path/to/AzurPromiliaData   # 界面词 中 -> 日，补进 module/base/words_jp.json，已有的不动
python -m dev_tools.route_extract grid --data ...         # 路线规划的可走网格（用游戏的导航网格 nav_meshes，没有时用 objects.json 和地图贴图），--check 同上
python -m dev_tools.event_sim_extract --data /path/to/AzurPromiliaData   # 养成活动的数据（assets/event/sim/<活动 id>.json），新的修行活动只要重跑
python -m module.config.gen                               # 配置选项由关键字生成
```

首领各条血量的占比（`enemy.hpIndex`）从 `apc/` 旁边的 `CN/tables/enemy.json` 读取，所以要用完整的仓库目录。

生成器只改有变化的文件，并删除不再引用的图标；表结构变了的话先看 diff 再提交。

`--data` 必须是一次完整生成的投影（数据仓库 `apc/`，或带全部导出参数 `--icons --map-textures --nav-meshes --colliders --quest-graphs --gate-shapes --extra-texts <日服表>` 的一次 `project-current`）：少了哪类导出，生成器就会把对应的图标、模板当作已删除。不由本生成器生成的关键字模块（`tasks/home/keywords/saddle_recipe.py`）列在 `KEPT_MODULES`，包的 `__init__` 继续导入它。

## 生成的模块

所有类都继承 `module/ocr/keyword.py` 的 `Keyword`：`id`（游戏表 ID）、`name`（变量名 `类名_ID`，可作配置选项值）、`cn` / `en` / `jp`。手写的类在各包的 `classes.py`，其他文件不要手改。

| 包 | 类 | 内容（游戏表） |
| --- | --- | --- |
| `tasks/dungeon/keywords` | `DailyDungeonTab`、`DailyDungeon`、`DailyStage` | 日常委托页签（基础材料 / 首领挑战 / 武备获取）；关卡家族（银光闪闪 …，20 个），`difficulties`、每个难度的 `stage_id` / `dungeon_id` / `stamina` / `recommended_level` / `unlock`，`reward_preview`（`dungeon_material*`） |
| `tasks/crisis/keywords` | `CrisisStage`、`CrisisDifficulty` | 危机讨伐 46 关：`kind`（regular / surprise）、`difficulty`、`recommended_level`、`cost`（难度 II 为 1 晶钥石 `currency 411`，III 为 1 异辉晶钥石 `412`）（`dungeon_crisiscrusade*`） |
| `tasks/weekly/keywords` | `WeeklyBoss`、`WeeklyStage` | 往厄残影首领（暗焰兽 …）及各难度消耗（40 原初之流）、推荐等级（`dungeon_weekly`） |
| `tasks/abyss/keywords` | `AbyssMode`、`AbyssStage`、`AbyssRoom`、`AbyssStarTask`、`AbyssMilestone`、`AbyssRotation`、`AbyssBuff`、`AbyssText` | 日渡尘影：模式 3 个（塑流圜影、恒溯圜影、汐变圜影：类型、队伍数、关卡、星级奖励的星数、开启条件 `13111#<关卡>`；汐变圜影随期轮替，`rotations`、`stage_keywords(now)`、`direct_pass` / `skip(best)` 新一期直接三星通关的层数）；关卡 35 个（`index` 1–7、队伍数、每队一间 `rooms`：副本、怪物等级、时限秒数、表里的体力（needPower 20，实际不扣：12-04 七场战斗体力只随时间回复）、推荐属性、可选 buff；三颗星的条件与文字 `stars`、首通奖励 `first_clear`、`previous`）；星级奖励（名为页面上的 获得9颗星星）；汐变圜影各期（服务器时间起止、`AbyssRotation.current(now)`）；buff；页面文字（`words` 里有文字的行，`pattern()` 把 {0} 变成数字组）（`abbys_*`、`dungeon`、`words`） |
| `tasks/combat/keywords` | `CharacterKit`、`KitSlot`、`CombatSkill`、`SkillLevel`、`KiboSpecial`、`Element`、`ElementMark` | 可玩角色 23 个的战斗配置：主 / 副属性（`Element` 即 `element_type` id）、职业、两位主角的性别（199001 女、199002 男）、技能槽位（游戏的槽位号 `slot` 与 `role`：attack、heavy_attack、skill 星鸣技、ultimate 星决技、command_kibo、dodge_forward / dodge_back、limit_evade 极限闪避、double_jump、exit / entry 星携技、dodge_attack、extreme_counter 极限反击、coop、counter 反制、aerial；`kit.skill('ultimate')`）、换人技 `swap`、战斗 HUD 头像模板；技能 750 个（冷却毫秒、冷却段数、能量消耗、按键触发类型、按住超时、打断优先级、Tag；每级显示冷却 / 能量 / 数值，`description(level)` 取该级或最近有文字等级的描述；战斗图标模板 `icon_file`）；奇波专属技 239 个（专属技能、合击，HUD 奇波按钮图标模板）；属性与克制 `against(defender)`（‱）；元素印记 1–9（`common_annotation` 自己的 id，`element` 为所属属性，持有 / 消耗效果）（`hero`、`hero_battle_info`、`hero_clothing`、`skill`、`skillsub_logic`、`skill_level`、`pet`、`common_annotation`、`element_type`） |
| `assets/combat/icons/` | — | 技能战斗图标与角色战斗 HUD 头像（HeroM），格式同地图图标；`index.json` 记录 图标路径 → 文件、源尺寸、使用它的关键字（`CombatSkill_<id>`、`CharacterKit_<id>`、`KiboSpecial_<id>`） |
| `tasks/daily/keywords` | `ActivityQuest` | 日常 / 周常活跃 20 条：`tab`、`target`（进度分母）、`points`（x20 / x40）、`jump`（`activity`） |
| `tasks/battle_pass/keywords` | `BattlePassTask` | 游记任务：`tab`（daily / weekly / season）、`target`、`exp`（`battle_pass_task`） |
| `tasks/home/keywords` | `HomeBuilding`、`HomeProduct`、`HomeCooking`、`HomeSeed`、`HomeFood`、`HomeOrder` | 建筑组（生产组、队列数、奇波工作与工种、体型、按家园等级的数量上限）；制造配方（产出、材料、时间）；烹饪配方（如小份波波饼：4 金麦，10 秒，5 个品质的产出；`Material.quality=False` 是不计入品质的材料，如禽肉卷饼的新鲜的禽肉）；种子（普通金麦种子：900 秒，每颗收 4；果树 `grow_seconds` 到第一次收获、`regrow_seconds` 每次再生；`seed_odds` 下一星种子 / 同种子 / 无，‱）；食物（`pet_satiety` 进家园饱腹度）；订单（需求、奖励；同名订单有多条，用 `find_all`） |
| `tasks/home/keywords` | `HomeLevel`、`HomeLaborType`、`HomeLaborJob`、`HomeLaborEfficiency`、`HomeTalent`、`HomeSellPrice`、`HomeShopGoods`、`HomeTechnology`、`HomeForging`、`HomeRanchDrop`、`HomeBuildingRecipe` | 家园等级（工人、牧场工人、餐桌饱腹度、`cap(group)` 建筑数量上限，如 18 级旱田 24 块、良田 4 块）；工种、工作（饱腹消耗 秒/点）、劳作分数效果表（‱）；天赋；交易站收购价；栗栗花商店商品（种子包、价格、限购、刷新、星识等级）；科技；锻造铺配方；牧场产物；工作台造建筑的配方（`tab` 301 生产：建筑与田地，303：装饰；材料、时间、解锁条件，科技解锁指向 `HomeTechnology`）（`home_level`、`home_building_num`、`home_labor_*`、`home_talent`、`home_exchange_item`、`goods`、`home_technology`、`accessory_product`、`home_drop`、`products` 产出为建筑的行） |
| `tasks/item/keywords` | `Item`、`Currency`、`resolve_item()` | 以上模块引用到的道具 / 货币：`quality`、`type`、游戏图标路径 `icon`、模板 `icon_file` |
| `assets/item/icons/` | — | 道具图标，`<源 PNG sha256 前 16 位>.webp`，最长边 128 px，带透明通道；`index.json` 记录 图标路径 → 文件、源尺寸、使用它的道具 |
| `tasks/map/keywords` | `MapPlane`、`MapRegion`、`MapZone`、`MapPlace`、`MapLabel`、`Teleport`、`MapMarkerType`、`SceneDoor`、`ScenePoint` | 有小地图贴图的地图 19 张（新芽山谷 100000、弗利斯城邦 101000、家园 701001、夏露露村 200000 …）：贴图、切块、解出尺寸、中心、场景尺寸、旋转，`world_to_map()` / `map_to_world()`；区域 9 / 等级区 33 / 地点 43 的多边形，`at(plane, x, z)` 查点所在区域；大地图地名 44 个；传送点 29 个（星脉节点 / 简易节点 / 日渡塔遗迹）+ 跨地图出口 4 个：位置、落点、到达地图、显示条件、图标；大地图筛选类型 36 个（`world_area`、`world_borthpos`、`world_filter_mark`、`world_filter`）；场景之间的门 28 个（`SceneDoor`：门所在地图与位置、交互文字「传送」、出现 / 消失条件、落点；`into(plane)` 进入某地图的门，如弗利斯领主家 263000 的门在弗利斯城邦 (188.0, 622.6)，`out_of(plane)` 它的出口）；任务传送与 HUD 追踪、门的落点 245 个（`ScenePoint`：`QuestAction.transfer` 的 id → 场景、地图、位置、朝向）（`worldmap_<scene>` 交互动作 10、`world_borthpos`） |
| `tasks/world/keywords` | `WorldBoss` | 大世界首领 7、头目 18、幻域兽 2：位置、落点、怪物组、可捕捉的奇波、出现条件、首通宝箱奖励（`world_filter_mark` type 11 / 96、`world_enemy_group`、`boss_first_chest_drop`） |
| `tasks/gather/keywords` | `GatherCategory`、`GatherItem`、`CollectionBuilding` | 采集物页签 5 个、采集物 48 种（道具、产出它的 spawner、各地图节点数）、野外采集建筑 36 座（`world_collecting`、`home_collection_world`） |
| `tasks/kibo/keywords` | `KiboSpecies`、`KiboEgg`、`KiboLabour` | 奇波 258 种（属性、阶别、可否捕捉、栖息地点、劳作工种与评分、野外摆放数）、奇波蛋 94 种（孵化时间、能确定时孵出的奇波）、工种 9 个（`pet`、`pet_home_talent`、`pet_egg`、`home_labor_type`） |
| `assets/map/<plane>/objects.json` | — | 地图上全部静态摆放物（约 9000 个 / 张），按分类（`stone` `ore` … `chest` `astraxiom` `challenge` `kibo_puzzle` `wumi` `enemy_fixed` `boss` `kibo` `kibo_egg` `star_node` `collection_building` …）列出 `[x, z, y, id, spawner, region, ref]`；`ref` 的含义写在文件头（怪物组 / 奇波 / 奇波蛋 / 标记点）；文件头还有刷新规则 `reborn`（spawner → `spawnerReborn`）和出现条件 `appear`（物件 → `appearCond`） |
| `assets/map/<plane>/walk.{png,json}` | `nav_meshes` | 路线规划用的可走网格，2 m 一格：不可达 / 陆地 / 水 / 道路 / 贴近障碍，由 `dev_tools/route_extract.py` 从游戏为场景烘焙的导航网格（角色半径 0.5 m、坡度 50°、台阶 0.45 m）生成：网格按 0.5 m 栅格化，上下两层（桥和桥下的河、悬崖顶和崖下的地面），相邻地面高差超过 1 m 且没有一层接得上的是悬崖；一格一半以上没有地面为不可达，离不可达 1.25 m 以内为「贴近障碍」（代价 3，绕得开就绕），网格的水与道路标签（tag 1 / 4）为水和道路；边界和空气墙 SDF、离已知点 120 m 以外仍为不可达。没有导航网格的地图仍用 4 m 的贴图网格（水的颜色模型、物件位置和高度）。终点在不可达格（矿在石头上、果树）时从 6 m 内最近的可走格起算，也不在网格上相连的小岛上找路 |
| `assets/map/<plane>/navmesh.npz` | `nav_meshes` | 可玩区域内的导航网格三角形（x、z）、标签、连接与图块交界处的通道，以及玩家在网格各连通块之间的连接（`player_*`：台阶 ≤ 0.6 m、跳上 ≤ 1.5 m、跳过 ≤ 2.5 m 的缺口、跳下 ≤ 6 m（单向），两端边界相对且中间没有更高的地面；上限为估计值，未实测），由 `route_extract.py grid` 一并生成；路径经过这些连接时，起跳点是带 `kind`（step / jump / gap / drop）与 `height` 的 `LinkPoint`，下一个点是落点；`tasks/map/route/navmesh.py` 在三角形上做 A*，再用漏斗算法拉直（贴墙的通道端点内收 0.6 m）。`WalkGrid.path()` 先问网格：两端在同一连通块、不穿过网格里网格不知道的障碍（灌木、矿、卡住过的格子；穿过时去掉那几个三角形再问，最多 6 次）、长度不超过直线的 1.5 倍或 +10 m 时用它，否则用格子 A* |
| `assets/combat/route/<场景>.npz`、`index.json` | — | 危机讨伐手动战斗里几处「前往调查」之间的路（`dev_tools/combat_route_extract.py`）：地点取自场景摆放物的 `autoBattleIndex` 顺序（`worldmap_<场景>`），路沿场景美术的导航网格求最短，每 0.5 m 一格记录剩余米数和地面高度；离墙或边缘 2.5 m 以内的格子代价更高，旁边有宽路就不钻窄缝。落差 4 m 以上的边缘单独标出（数组 `fall`），7 m 以内代价更高，路离悬崖远一些；高于 0.4 m 的台阶算作墙或要跳的坎，不算走得上去。每一段的地面都从关卡起点算起：掉下去后游戏把人放回起点，先按上一处的路走回去，再走这一段。副本到场景没有直接的表，按敌人种类、数量和波次对应，46 关各只有一个场景符合；只有一处地点的场景不生成。导航网格不连通的两段（620 第 3 处、637 第 2 处）改用场景碰撞体求路，小缺口和台阶跳过去，由走法起跳。一格有上下两层地面时，记录从上一处走过去的那一层。620 第 3 处实机从悬崖边掉下去过，637 第 2 处要翻一段乱石，两者都未经实机验证，自动选关先跳过这两个场景的关卡（`stage_route.UNPROVEN`），实机赢两次才放开；630 已由 10202 和 10405 两场胜利验证（12-23）。`tasks/combat/stage_route.py` 读取地图并推算她站在哪：标记的米数和方向之外，标记在画面里的高度给出她脚下的高度（镜头竖直视角 60°，对照 10405 实机 38 帧，中位误差约 3 像素）；画面按拍下的时间算，不按看到的时间算；朝悬崖走和拐弯时一步一停，一步没走动就换个方向 |
| `assets/map/icons/` | — | 上面关键字用到的地图图标，格式同道具图标；`index.json` 记录 图标路径 → 文件、源尺寸、使用它的关键字 |

道具引用统一为 `(table, id, amount)`，如 `('currency', 3, 30)` = 30 原初之流，用 `resolve_item(ref)` 取对象。

## 在任务里使用

```python
from tasks.dungeon.keywords import DailyDungeon
from tasks.item.keywords import Item

stage = DailyDungeon.find(self.config.DailyDungeon.Stage)   # 配置值是 'DailyDungeon_101'
cost = stage.stage(2).stamina                                # 30

for row in self.ocr_rows():                                  # OCR 结果
    keyword = DailyDungeon.find_ocr(row.ocr_text)            # 容错：NFKC、去空白标点、包含、相似度
```

- `find(x)`：关键字对象 / ID / 变量名 / 任意语言的原文（规范化后完全相等），找不到抛 `KeywordNotFound`。
- `find_ocr(text, candidates=..., threshold=0.75)`：OCR 用，先精确，再“OCR 文本包含唯一关键字”（`银光闪闪 II`），再相似度；可用 `candidates` 限定为当前页签。
- 图标识别：`Item.icon_file` 是透明背景的完整图标，屏幕上的图标会缩放并叠在品质底板上，匹配前先按格子大小缩放模板、用 alpha 作掩码。

### 大世界：坐标与地图

位置一律是世界坐标（米）`(x, z)`，x 向东、z 向北，和游戏表一致；像素只在和图片打交道的模块里出现。

```python
from tasks.map.keywords import MapPlace, MapPlane, MapRegion, Teleport
from tasks.gather.keywords import GatherItem

plane = MapPlane.find('新芽山谷')                   # MapPlane_100000，8×8 张 1024 px 切块，2100 m
u, v = plane.world_to_map(-92.7, -511.3)           # 贴图像素 (3691.5, 5918.9)，第 0 行在北
x, z = plane.map_to_world(u, v)                    # 换回世界坐标
MapPlace.at(plane, x, z).cn                        # '猎影丘陵'，MapRegion.at(...) 是 '狼嚎平原'

node = Teleport.find('狼嚎平原·星脉节点')            # 大地图详情标题即关键字文本
node.position, node.landing                        # 物件 (-227.322, -602.819)，传送后站在 (-220.018, -611.864)
tracker.set_plane(node.arrival_plane, node.landing)   # MinimapTracker 从落点开始跟踪

ore = GatherItem.find('风铜矿')                     # 产出它的节点：objects.json 里 spawner 属于 ore.spawners 的行
```

- 贴图像素：u 向右、v 向下，原点在贴图左上角；切块地图是拼接后的整图，`tile(u, v)` 给出 `(行, 列)`。`texture_size` 是 Android 上**解出**的尺寸，单张地图解出 1024 px，小于表里的 `map_size` 2048。
- `rotation`（`mapRotation`）是世界顺时针转入贴图的角度：家园 90°（东在贴图下方），夏露露村 180°；用场景物件叠在贴图上核对过。
- 贴图本身不在 APC 仓库里：切块、总览、SDF 遮罩和图标在数据仓库 `apc/map_textures/`（无损 WebP，`map_textures.json` 记录资源路径、尺寸、所属地图和行列），定位用的特征图由 `dev_tools/map_extract.py` 生成。
- 区域多边形会重叠（等级区跨区域），`at()` 取包含该点的最小多边形；区域多边形没盖到的地方，`MapRegion.at()` 用该点所在等级区或地点的上级区域。

### 大世界：路线

`tasks/map/route` 把数据变成路线：选目标（采集物、物件分类、奇波、首领），按最近的已解锁传送点落点分组，组内最近邻 + 2-opt 排序，切成有长度上限的段，每段从一个落点出发；直线穿过湖、陡坡或不可达区域时换成网格上的 A* 绕行点。

```python
from tasks.map.route.planner import plan_route
from tasks.map.route.record import RouteRecord
from tasks.map.route.target import select_targets

record = RouteRecord.for_config(self.config.config_name)        # config/<配置名>.route.json
targets = record.filter(select_targets(100000, items=['风铜矿'], categories=['chest']))
plan = plan_route(targets, teleports=unlocked)                   # unlocked: 大地图上已激活的 Teleport
for leg in plan.legs:                                            # leg.teleport → 落点 leg.start
    for stop in leg.stops:                                       # stop.kind == 'via' 只是途经点
        ...
        record.done(stop.target)                                 # 或 record.failed(stop.target)
record.save()
```

- 刷新规则来自 `spawnerReborn`：采集物 `2` 每天 04:00（UTC+8）刷新，奇波蛋 `1|252000` 拾取后 70 小时（1501 / 1502 组的蛋窝按 `world_reborn_group` 每 3 天的 04:00 整组换一批），怪物 `6|600` 打完 10 分钟；没有规则的（宝箱、解谜、星律）不再出现。
- `plan.stats()` 给出段数、每个目标的步行米数、目标间直线穿水 / 穿不可达的比例；`python -m dev_tools.route_extract stats --data ... --tables <数据仓库>/CN/tables --out <私有目录>` 在贴图上画出路线（图里是游戏贴图，不进仓库）。
- `WalkGrid.learn(track)` 把实际走过的轨迹标成可走、代价更低，可存成配置目录下的文件；可走网格本身只来自数据。

## 在配置生成里使用（`module/config/gen.py`）

选项列表和翻译在生成时从关键字注入，yaml 里只写默认值：

```yaml
# module/config/combat/combat.args.yaml
DailyDungeon:
  args:
    Stage:
      value: DailyDungeon_101
      option: [DailyDungeon_101]   # 由 gen.py 覆盖
```

```python
# module/config/gen.py
from alasio.config_dev.parse.base import args_yaml_postprocess, i18n_json_postprocess
from alasio.ext.deep import deep_set


class Generator(IndexGenerator):
    @args_yaml_postprocess('combat')
    def daily_dungeon_options(cls, data):
        from tasks.dungeon.keywords import DailyDungeon
        options = [d.name for d in sorted(DailyDungeon.all(), key=lambda d: (d.tab_keyword.sort, d.sort))]
        return deep_set(data, keys='DailyDungeon.args.Stage.option', value=options)

    @i18n_json_postprocess('combat')
    def daily_dungeon_i18n(cls, data):
        from tasks.dungeon.keywords import DailyDungeon
        for d in DailyDungeon.all():
            for lang in ('zh-CN', 'en-US'):
                # en 暂无数据时 text() 回落到中文
                label = f'{d.tab_keyword.text(lang)} - {d.text(lang)}'
                data = deep_set(data, keys=['DailyDungeon', 'Stage', lang, 'option_i18n', d.name], value=label)
        return data
```

## 注意

- ID 是游戏策划表 ID，同一版本内稳定；与 2025 年测试版历史导出（`PotRooms/AzurPromiliaData`）大量不同（历史 812 个道具 ID 中 633 个在当前客户端已不存在），不要沿用历史 ID。
- 名称以游戏表为准，旧代码里的简称不同：订单“狼神石俑批量委托”需求道具是 `迷你狼神石俑`，“兽肉收购”是 `新鲜的兽肉`；金麦有 普通 / 优质 / 卓越 / 完美 / 臻品 五个品质道具；旧代码的“危机金券 / 蓝券”在游戏里叫 晶钥石 / 异辉晶钥石。
- 消耗写的是表里的配置值；实测体力在领取奖励时扣除，`reward_preview` 只是展示，不是掉落概率。
- 大世界里只有静态摆放的东西：随机精英、野外奇波蛋、特殊奇波等由服务器刷出（标记点 `worldId 0`），表里只有模板；传送点是否已激活也是账号数据，要从大地图上看。
