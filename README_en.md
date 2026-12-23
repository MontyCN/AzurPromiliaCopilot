**| English | [简体中文](README.md) |**

# AzurPromiliaCopilot

Azur Promilia auto script | APC, a bot for Azur Promilia (蓝色星原：旅谣), based on the next generation of the ALAS framework, [Alasio](https://github.com/LmeSzinc/Alasio).

This project is driven by Fable, Opus, Astra, Neon and Carbon. The repo owner only makes wishes and tortures the agents, and the over-defensive parts of the code are GPT's doing, so please don't flame. Someone beg lme to write APAS, I just want a script (

[![Website](https://img.shields.io/badge/Website-apc.moe-2454f2)](https://apc.moe)
[![CI](https://github.com/X-Zero-L/AzurPromiliaCopilot/actions/workflows/ci.yml/badge.svg)](https://github.com/X-Zero-L/AzurPromiliaCopilot/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/X-Zero-L/AzurPromiliaCopilot?include_prereleases&color=4e4c97)](https://github.com/X-Zero-L/AzurPromiliaCopilot/releases)

![gui](docs/images/gui_en.png)

[![The 04:00 reset, unattended](docs/media/showcase.webp)](docs/media/apc-0400.mp4)

After the 04:00 reset the scheduler restarts the game and works through login rewards, freebies & Pami Post, homestead hatching/production, growth planning, 日渡尘影, shop exchanges, Kibo Duel, daily activity, and battle pass with nobody at the controls (recorded on a real device, [full video](docs/media/apc-0400.mp4), 2:32).

## Features

APC starts the game, restarts it after the 04:00 reset to claim the monthly card and the sign-in, restarts and reruns a task when the game gets stuck or quits, and updates itself. Turn on the tasks you want and leave them to the scheduler. For what each task does in detail and its settings, see the [full feature reference](docs/FEATURES_en.md).

**Daily & freebies**

- **Daily rewards**: sign-in, mail, monthly card, daily / weekly activity, the battle pass, 星之旅录, event tasks, free shop packs and achievement rewards are claimed for you.
- **Stamina potions**: potions about to expire are used first, the rest only when stamina runs short, keeping the amount you set.
- **Shops**: gacha tickets first, then the purchase-limited goods of each shop, every day; never spends premium currency, not on stamina either (the weekly 原初水滴 of Shiny Treasures is bought with homestead coins by default). Open-world shops and redeem codes are off by default.

**Commissions & challenges**

- **Daily Commissions**: spends stamina on the materials your growth plan lacks most, claims chests at up to 3x so the same stamina takes fewer fights, and lowers the difficulty when a stage cannot be won.
- **Weekly Remnant, Crisis**: the weekly rewards and the free keys are used up for you.
- **Limited events**: the stages of 祖灵战歌 for the bonus claims of each day; the training sims 花会缘结之约 and 刃鸣！狩猎盛典！ are played run after run to their endings (still being tested, off by default).
- **Stages you have never cleared**: where the game gives no auto battle, APC fights by hand with your team's skills, then reruns the stage on auto battle for the chest.
- **Main quest stages, Training**: finishes first clears, three stars and training lessons for premium currency, with no stamina spent; 日渡尘影 and Trial of the Stars can be played stage by stage too (off by default).

**Homestead**

- **Collecting and farming**: one-tap collect, plants what orders and cooking need, buys seeds at the shop when short.
- **Production and orders**: cooking, the mill, hatching and the production buildings are queued for you, orders are handed in when ready, and the weekly trading-post tasks get done.
- **Staffing and insight**: kibo go to buildings and ranches that need workers, and insight points are spent; placing finished buildings is off by default, turn on "Cultivate fields" for it.

**Growth**

- **Growth planner**: works out what your characters still need and how many days of farming that is; Daily Commissions picks stages by it (read-only, spends nothing).
- **Gift boxes**: random and fixed packs are opened; selector boxes stay closed by default, set them to "by plan" and they pick what your teams need.
- **Growth**: one level-up a day for the activity task, and raises the team to the level cap; spends materials and currency, off by default.
- **Affinity**: claims affinity rewards daily and gives each character the gifts they like, buying more with shiny coins when needed.

**Kibo**

- **Codex, hatching and catching**: reads the codex every week; the hatchery and field catching both go for the kibo you are missing first, and the weekly catch target is spread over the days.
- **Kibo farm**: farms one kibo and its evolution line round its spots (e.g. the butterflies), sweeps them right after 04:00, and catches a shiny one with 星结 cards only (off by default).
- **Kibo Duel**: challenges duellists you have not beaten yet, claims level rewards and does the daily and weekly participation tasks.
- **Kibo skill survey**: casts kibo skills in a daily commission that costs no stamina, for the codex cast tasks and their 尤尼 (off by default).
- **Kibo planner and growth**: works out what your battle kibo need to evolve and grow, and can do it for you (spends currency, off by default); never releases a kibo by default, only if you switch releasing on under Kibo Box, and then only plain duplicates by the rules you chose.

**Open world**

- **Exploration**: teleports, finds its way and flies on mounts to collect Astraxiom, 乌咪, viewpoints, books, boost facilities and field chests until each region's exploration is full (off by default).
- **Exploration challenges and minigames**: plays the challenges and minigames on the map for three stars (still being tested, off by default).
- **Field fights and farming**: fights field elites for the weekly tasks, gathers and farms element particles (off by default); offers Astraxiom when enough has piled up.
- **Off-color, flash and star-color kibo**: when the icon of one shows nearby during a task, APC stops attacking, goes to catch it with star-link cards only, then carries on, and sends a message to your phone. It can also just tell you.
- **Main story and side quests**: advances the main story and the side quests you accepted like a player (in development, off by default).

**Tools**

- **Presets**: three one-click plans: Casual, Full Auto and Overnight Shiny.
- **Team setup**: builds two teams from the characters you own and picks a kibo for each character.
- **Game settings calibration, device check**: sets the game settings in one click, checks the connection, resolution and screenshot speed, and tells you what to fix.
- **Map sweep**: rides across the maps, records chests and looks for shiny kibo.
- **Notifications and daily report**: a phone message when APC stops, needs you or finds a special kibo, and one report a day (nothing is sent until you choose a channel).
- **Feedback pack**: packs the log and settings for a bug report, without UID and keys.
- **Now running**: above the log, the overview shows the running task, its current step and what comes next.

Runs on: Android emulators / phones (ADB), or emulator-free web cloud gaming and Bilibili cloud gaming; desktop apps for Windows / macOS / Linux, web mode and Docker.

## Install [![](https://img.shields.io/github/downloads/X-Zero-L/AzurPromiliaCopilot/total?color=4e4c97)](https://github.com/X-Zero-L/AzurPromiliaCopilot/releases)

Download the package of your system from [Releases](https://github.com/X-Zero-L/AzurPromiliaCopilot/releases), unzip it and open `AzurPromiliaCopilot`. Python and ADB are included. Later versions update inside the app (0.3.0 needs one manual upgrade).

[Installation guide](docs/INSTALL.md) (in Chinese): desktop app, web mode, Docker Compose, running from source.

> **No Android emulator?** Yes, that works. Open **Cloud Game** in the sidebar, switch to cloud gaming and sign in; APC runs the web version of the game in your local Chrome / Edge in the background, with no emulator and no ADB. On the Bilibili server you can sign in to Bilibili cloud gaming by scanning a QR code with the Bilibili app.

> **Which servers?** CN Official (official site / TapTap / 好游快爆) and CN Bilibili, on Android and on cloud gaming; the JP server is experimental. The game runs at 1280x720 landscape; cloud gaming is set up by APC.

## Import and export settings

Select the source profile and choose **Import / Export Config → Export JSON** in the sidebar. In the new installation, select the destination profile and stop its scheduler. Choose the JSON file, review the changes and select **Confirm import**. Download the automatic backup before refreshing if you want a local copy.

The file includes task switches, preferences and recognized squad selections. Device connections, credentials, progress and Kibo Box settings stay local. For older installations without the export menu, see the [migration guide](docs/INSTALL.md#迁移配置).

## Using the Scheduler Correctly

- **Tasks and the scheduler**

  Every task runs on its own and sets its own next run when it finishes. Daily Commissions waits for stamina to regenerate, Weekly Remnant waits for Monday 04:00 once its claims are used, reward tasks wait for the 04:00 daily reset.

- **The daily reset**

  At 04:00 the scheduler restarts the game first, the monthly card and the sign-in that pop up at login are claimed, then the other tasks run.

- **The right way**

  The wrong way is to enable one or two tasks and manage them by hand. The right way is to enable every task you find useful, leave them to the scheduler and forget about the game.

## Game Settings

APC automatically calibrates these once per new device on first login (and provides **Utilities -> Game Settings Calibration** to re-apply anytime), or you can verify them manually in-game (**1280x720 landscape** at **240 or 320 DPI** recommended on Android emulators, with emulator super-resolution / sharpening / color filters turned off):

| Setting | Value |
| --- | --- |
| 画质 (graphics) | 性能 (performance, with 自适应画质 / Adaptive Graphics Off) |
| 小地图锁定模式 (minimap lock) | 锁定方向 (lock direction) |
| 追踪引导线 (tracking guide line) | 永久开启 (always on) |
| 野外 BOSS 登场演出 (field boss entrance) | 关闭 (off) |
| 操作布局 (control layout) | 默认 (default) |

Cleared stages are fought by the game's auto battle, a first try by APC by hand, so leave some margin when picking the difficulty. APC puts slot 1 of the team on the field before entering a commission (configurable), so put your strongest character in slot 1.

## Feedback, Feature Requests & Contributing

Quick links are built right into the APC sidebar and the **Settings / Updater** pages, or you can jump directly here:

- **Report a Bug**: [Open a Bug Report](https://github.com/X-Zero-L/AzurPromiliaCopilot/issues/new?template=bug_report_en.yaml)
  - Make sure you run the latest version, at **1280x720 landscape** (emulator super-resolution / sharpening / color filters off), with in-game **Graphics Quality = Performance** (Adaptive Graphics Off) and **Minimap Lock Direction** enabled (or run **Utilities -> Game Settings Calibration**).
  - Upload the error log: under `log/error` there is a zip named after the time, with log.txt and the latest screenshots. If it is not an error but unexpected behaviour, send the log of the day in `log` and at least one screenshot of the game.
  - Mask your UID / nickname in the bottom corners of screenshots before posting.
- **Request a Feature**: [Open a Feature Request](https://github.com/X-Zero-L/AzurPromiliaCopilot/issues/new?template=feature_request_en.yaml)
  - Have a new game activity, smarter task strategy, or UI improvement in mind? Share it here (attaching a 1280x720 screenshot with your UID covered speeds up adaptation).
- **Submit a Pull Request**: Want to build a feature or fix an issue yourself? Check the development docs below and open a [Pull Request](https://github.com/X-Zero-L/AzurPromiliaCopilot/pulls).

**Community group**: the APC development / feedback QQ group is **1140717120**. The author rarely reads the group, so please [open an issue](https://github.com/X-Zero-L/AzurPromiliaCopilot/issues/new/choose) for problems and send a PR for features you want to build.

<img src="docs/images/qq_group.webp" alt="APC QQ group 1140717120" width="240">

## Known Issues

- **Servers and resolution**: CN Official and CN Bilibili are supported, the JP server is experimental, and the global server will be adapted once it launches. The game must run at 1280x720 landscape; turn off emulator picture enhancement, super-resolution, sharpening and colour filters.
- **Some JP crisis stages cannot be cleared**: JP dungeons have no auto battle, so stages that need a walk to a 調査 point after the first phase (e.g. うるさすぎる) fail; pick a pure fight stage (e.g. 幻惑の舞).
- **Open-world exploration and minigames are still being tested and off by default**: when the minimap is covered, a prompt does not show or the character lands on the wrong level, APC stops that attempt and retries later. The in-game Exploration panel of each region is the true clear count.
- **High stages you have never cleared may not be won**: APC leaves a fight it cannot win (no chest, no stamina spent) and Daily Commissions lower the difficulty for the day; the upper floors of 日渡尘影 wait for the character level cap to rise. Put your strongest character in slot 1.
- **The main story is in development and off by default**: at a step it cannot do (handing in items, cooking, story dungeons and so on) it stops with a screenshot; do that step by hand and let APC carry on.
- **When GitHub is unreachable**, the update page shows an error; APC keeps working, and the install guide describes a manual upgrade.
- **An unexpected popup** that APC does not know makes a task stuck, the scheduler then restarts the game and reruns the task. Please report it as above.

Finer limits and development progress are in the [roadmap](docs/PLAN.md) (in Chinese).

## Development

- [Development guide](docs/DEVELOPMENT.md) (in Chinese): tasks, pages, assets, OCR and tests, state loops as in ALAS / SRC.
- [Game data](docs/DATA.md) (in Chinese): stages, quests, items, recipes and item icons come from the game's own tables, the extracted data is in [AzurPromiliaData](https://github.com/X-Zero-L/AzurPromiliaData).
- [Roadmap](docs/PLAN.md) (in Chinese). Pull requests are welcome.

## About APC

APC is a mod of Alasio. The scheduler, config, backend, frontend, logs and desktop shell are Alasio's; APC adds what is specific to the game: device, recognition, page routing and tasks. It is written the ALAS and SRC way: every run reads the screen and acts on what is there, nothing half-done is saved, and when the game gets stuck the scheduler restarts it and reruns the task.

## Acknowledgements

- [Alasio](https://github.com/LmeSzinc/Alasio): the framework itself, scheduler, config, backend, frontend and desktop shell.
- [AzurLaneAutoScript](https://github.com/LmeSzinc/AzurLaneAutoScript) (ALAS): where it all started, task scheduling and long-term AFK design.
- [StarRailCopilot](https://github.com/LmeSzinc/StarRailCopilot) (SRC): task structure, page routing and combat flow, part of the code is ported from SRC.

Thanks to [LmeSzinc](https://github.com/LmeSzinc) and all contributors of these projects. Third-party components: [THIRD_PARTY.md](docs/THIRD_PARTY.md).

## License

[GPL-3.0](LICENSE)
