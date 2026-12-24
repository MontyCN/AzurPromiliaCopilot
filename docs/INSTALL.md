# 安装教程

## 下载

在 [Releases](https://github.com/X-Zero-L/AzurPromiliaCopilot/releases) 下载对应系统的压缩包：

| 系统 | 文件 |
| --- | --- |
| Windows 10/11 x64 | `AzurPromiliaCopilot-<版本>-win-x64.zip` |
| Linux x64 | `AzurPromiliaCopilot-<版本>-linux-x64.tar.gz` |
| Linux arm64（RK3588 等开发板） | `AzurPromiliaCopilot-<版本>-linux-arm64.tar.gz` |
| macOS 13+ Apple 芯片 | `AzurPromiliaCopilot-<版本>-mac-arm64.zip` |

压缩包里有 APC、Python 运行环境和界面程序，不需要另外安装 Python 和 ADB。同一页的 `SHA256SUMS` 可以校验下载是否完整。

## 运行

1. 解压到路径不含中文和空格的地方，例如 `D:\APC\`、`~/APC/`。不要放进 `Program Files`。
2. 打开 `AzurPromiliaCopilot.exe`（Windows）、`./AzurPromiliaCopilot`（Linux）或文件夹里的 `AzurPromiliaCopilot.app`（macOS）。第一次启动要多等十几秒。
3. 选择运行方式（二选一）：
   - **方式 A：云·蓝色星原（网页端，无需模拟器与 ADB，推荐零配置体验）**
     1. 点击左侧栏 **云游戏**，点击 **切换为云游戏（网页端）**。
     2. 点击 **在 APC 内登录（推荐）**（支持输入手机号与短信验证码，也可直接点击/拖动实时画面完成密码登录或滑块验证；本地桌面也可点 **独立浏览器窗口登录**）。登录成功后凭证会持久化保存在本机 `config/cloud_profile/` 目录中。
     3. 可在 **APC 设置 → 云游戏设置** 调整画质（蓝光 12Mbps / 超清 7Mbps）、帧率（30 / 60）、后台无头运行和空闲自动退出。本机只需装有 Edge / Chrome / Chromium 即可，无需 ADB。
   - **方式 B：安卓模拟器 / 手机（ADB）**
     1. 打开 **APC 设置 → 模拟器设置**，填写 **模拟器 Serial**：
        - 只开了一个模拟器时填 `auto`；
        - 否则填 `127.0.0.1:端口`，例如 MuMu 12 是 `127.0.0.1:16384`，雷电是 `127.0.0.1:5555`。`emulator-5554` 这种写法也可以。
     2. 模拟器打开 ADB 调试，分辨率设为 **1280×720 横屏**（推荐 **240 或 320 DPI**，并关闭模拟器的「画面增强 / 超分锐化 / 色彩滤镜」），装好官方国服或 B服并登录账号；游戏内画质设为 **性能**（关闭自适应画质）、小地图设为 **锁定方向**（APC 首次登录时会自动校准一次，也可随时在 **实用工具 → 游戏设置一键校准** 一键设置）。
4. 在 **委托**、**家园**、**收获** 里打开需要的任务，回到 **总览** 点 **启动**。

程序要留在解压出来的文件夹里运行，需要的话建快捷方式（Windows）或替身（macOS）。

## 网页模式

同一个文件夹也可以不开窗口，用浏览器访问，适合放在服务器或开发板上。

1. 编辑 `config/deploy.yaml`：
   ```yaml
   Backend:
     Host: 0.0.0.0              # 只在本机用就保持 127.0.0.1
     Port: 22467
     Password: 至少8位的密码      # 浏览器访问必须设密码
   ```
2. 启动：Linux / macOS 用 `./toolkit/bin/python3 gui.py`，Windows 用 `toolkit\python.exe gui.py`。
3. 浏览器打开 `http://<机器IP>:22467/`，输入密码登录。

- 想让机器开机后自动开始托管，启动命令加 `--run apc`（多个配置用逗号分隔）。如果上次是因为游戏报告客户端异常、账号被封禁，或者你设置了「停下来，等我启动」而停的，就不会自动开始，需要你在网页里点启动。
- 没配 SSL 时只能从本机和局域网访问。要从公网访问，配置 `WebuiSSLKey` / `WebuiSSLCert`，或者走 VPN / 反向代理。
- 密码连续输错 5 次，这个 IP 会被锁 10 分钟。改了 `deploy.yaml` 要重启才生效。

systemd 示例（路径和用户按实际修改）：

```ini
[Unit]
Description=AzurPromiliaCopilot
After=network-online.target

[Service]
User=apc
WorkingDirectory=/opt/AzurPromiliaCopilot
ExecStart=/opt/AzurPromiliaCopilot/toolkit/bin/python3 -s gui.py --run apc
Restart=on-failure
RestartSec=5
KillSignal=SIGINT
TimeoutStopSec=30

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload && sudo systemctl enable --now apc
```

## Docker Compose 部署（支持 x86_64 与 ARM64）

GitHub Actions 会自动构建多架构镜像（`linux/amd64` 与 `linux/arm64`）并推送至 `ghcr.io/x-zero-l/azurpromiliacopilot`。镜像已内置无头 Chromium（含中文字体）与 ADB，**无需安卓模拟器即可在服务器 / NAS / 开发板上直接挂官方网页云游戏**，也可通过局域网或容器网络直连 Redroid / 安卓模拟器。

1. 下载 `docker-compose.yml` 并启动：
   ```bash
   mkdir -p ~/apc && cd ~/apc
   curl -fsSLO https://raw.githubusercontent.com/X-Zero-L/AzurPromiliaCopilot/main/docker-compose.yml
   APC_PASSWORD=至少8位的密码 docker compose up -d
   ```
   - 如未设置 `APC_PASSWORD`，首次启动会自动生成 16 位随机密码写入 `./config/deploy.yaml` 并打印在 `docker compose logs apc` 中。
   - 如需容器重启后自动开始托管，可在 `docker-compose.yml` 或 `.env` 中设置 `APC_AUTORUN=apc`。
   - 如需连接局域网或同宿主机 Redroid 模拟器，可设置 `ADB_CONNECT=192.168.1.10:5555`（并在模拟器设置中填相同地址）。
2. 浏览器访问 `http://<服务器IP>:22467/`，输入密码登录即可（云游戏凭证与所有配置持久化在 `./config/`，日志保存在 `./log/`）。
3. 升级镜像：
   ```bash
   docker compose pull && docker compose up -d
   ```
   （追最新开发版可将 `APC_IMAGE_TAG` 设为 `edge`；本地从源码构建可执行 `docker compose -f docker-compose.yml -f deploy/docker/docker-compose.build.yml up --build -d`。）

## 从源码运行

```bash
git clone https://github.com/X-Zero-L/AzurPromiliaCopilot
cd AzurPromiliaCopilot
uv venv --python 3.13 .venv
# Alasio 用 APC 自己构建的 wheel（固定提交 + 补丁），从 Release 下载，或者 python deploy/build_alasio.py --out wheelhouse
uv pip install --python .venv/bin/python wheelhouse/alasio-*.whl
uv pip install --python .venv/bin/python -r requirements.txt
.venv/bin/python gui.py
```

开发相关见 [开发指南](DEVELOPMENT.md)。

## 升级

APC 会自己更新：启动时和每天 03:50 例行重启时更新到最新版本（先停下正在运行的任务，更新完重启后端再接着跑）。运行中每 5 分钟检查一次，有新版本时左侧 **更新** 页会提示，也可以在那里手动检查和更新。

- 更新源是 GitHub 上本项目的 `packs` 分支。连不上 GitHub 时更新页会显示错误，不影响使用，之后会自动重试；一直连不上就按下面的方法手动升级。
- 在线更新的是 APC 本身（任务、素材、配置项）和 Alasio（后端、网页界面）。Python 运行环境和窗口程序只随安装包更新，需要重新下载时发布说明里会写。
- 改动过的 APC 文件会在下次启动时被还原，配置（`config/`）和日志（`log/`）不受影响。
- 不想自动更新：把 `config/deploy.yaml` 里 `Update` 段的 `AutoUpdate` 改成 `false`，重启 APC 生效。例行重启时间是同一段的 `AutoRestartTime`，填 `null` 不重启。
- 用 `git clone` 从源码运行也会被更新成发布版本，开发用的检出请关掉自动更新，见 [开发指南](DEVELOPMENT.md#发布与更新)。
- 0.3.0 的安装包还没有更新源，要手动升级一次。

手动升级：

1. 关闭 APC。
2. 把新版本解压到一个新文件夹。
3. 把旧文件夹的 `config/` 整个复制过去，配置都在里面。
4. 打开新版本，没问题就删掉旧文件夹。

不要把新版本解压覆盖到旧文件夹上。

## 迁移配置

只想带走任务设置时，可以按配置导出 JSON。每个配置单独导出，文件保存在浏览器或桌面端的下载位置。

1. 选中要迁移的配置，点左侧 **导入 / 导出配置 → 导出 JSON**。导出时可以继续运行。
2. 打开新版本，新建或选中目标配置，停止该配置的调度和工具。点 **导入 / 导出配置 → 选择 JSON 文件**。只导入自己信任的 APC 文件，大小上限为 2 MiB。
3. 核对目标配置、将更新的项目和跳过的数量。确认后才会写入。文件里没有的项保留原值，旧版多出的项会跳过。如果预览后又改过配置，请重新选择文件。
4. 可以点 **下载导入前备份**，再点 **刷新配置**。需要撤销时，按同样步骤导入备份。运行 APC 的机器会在 `config/` 保留最近一次导入前的 `<配置名>.before-import.json`。重复导入相同设置不会覆盖备份。
5. 重新核对设备、游戏服务器和启用的任务，再启动调度。导入不会自动启动任务。

**迁移范围**包括任务开关、地图与子区域顺序、体力和养成偏好、商店筛选、游戏设置工具与编队偏好。自定义编队或牧场保留名单里有无法识别的名字时，那张卡片保留本机的设置。v0.4.11 及更早导出的文件缺少好感度、奇波养成执行、图腾等卡片：这些卡片保留本机的值，对应任务也不会被打开，需要时请自己开启。JSON 不包含设备连接、云游戏登录、通知凭据、兑换码内容、奇波小屋整理、异色首领处理方式、地区重置指令、下次运行时间、探索记录、仪表盘进度或日志。

**旧版本没有导出入口时**，请先按上方的手动升级步骤，在同一台电脑把旧版 `config/` 复制到新版本，再从新版导出。该目录可能包含私密数据，不要发给其他人。旧桌面窗口通过在线更新后如果无法下载 JSON，可用[网页模式](#网页模式)访问同一配置，或使用包含新窗口程序的完整安装包。

## 常见问题

- **Windows 提示“Windows 已保护你的电脑”**：安装包没有代码签名，点 **更多信息 → 仍要运行**。杀毒软件误报就把整个文件夹加入信任。
- **macOS 提示“已损坏”或“无法验证开发者”**：在终端执行 `xattr -dr com.apple.quarantine ~/APC/AzurPromiliaCopilot`（路径按实际修改），再打开。`.app` 要留在文件夹里，不要拖进“应用程序”。
- **macOS 窗口提示程序在临时目录里运行，或找不到 `deploy.yaml`**：从浏览器下载的程序会被系统挪到临时目录，读不到旁边的文件。退出程序，执行上面那条 `xattr` 命令，再重新打开。
- **macOS 窗口打开后一直空白**：0.4.17 及更早版本的问题，请重新下载 0.4.18 或更新的版本。
- **Linux 报 `SUID sandbox helper` 或 `Running as root without --no-sandbox`**：用 `./AzurPromiliaCopilot --no-sandbox` 启动。没有图形界面的机器用网页模式。
- **一直停在“正在启动后端”**：端口 22467 被占用了，多半是另一个 APC 还开着。关掉它，或者改 `config/deploy.yaml` 的 `Backend.Port`。原因看 `log/<日期>_gui.txt`。
- **运行出错**：任务日志在 `log/<日期>_apc.txt`，出错时的 log 和截图打包在 `log/error/` 下的 zip 里。反馈时用 **实用工具 → 生成反馈包**：它把需要的内容打包到 `log/feedback/`，去掉 UID、密钥和登录信息，并在日志里给出填好的 issue 链接。APC 不会上传，发出前请自己看一眼。
- **想在手机上收到通知**：在 **APC 设置 → 通知** 选渠道、填密钥，点启动发一条测试消息；没收到时原因写在日志里。
- **卸载**：删掉整个文件夹即可。窗口位置等界面缓存在用户目录的 `AzurPromiliaCopilot` 文件夹里，也可以一起删。
