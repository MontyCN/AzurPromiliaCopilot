**| English | [简体中文](FEATURES.md) |**

# APC feature reference

What each task does, which setting decides, and whether it is on by default, in the order of the menu on the left. For a short overview see the [README](../README_en.md#features), for setup the [installation guide](INSTALL.md) (Chinese), for technical details the [development plan](PLAN.md) (Chinese).

- Tasks marked "off by default" have to be switched on by you. All others are on in a new config.
- Every setting is explained right below it in the interface. This page only covers the main points.
- Game terms without an English name are kept in Chinese, as in the interface.

## True for every task

- APC never spends 秘虹晶 (premium currency), never pulls gacha and never buys stamina with premium currency.
- It never attacks a kibo it has recognized as off-color, flash or star-color, it only throws star-link cards at one. It does not attack a rare kibo (珍迹) either, unless you choose "Weaken, then catch". For enemies it cannot tell apart, see [Special Kibo](#special-kibo).
- It never releases a kibo, unless you switch releasing on under Kibo Box Organizer.
- It never uses the 幻彩 star-link card.
- APC blacks out your UID, your nickname and the phone number of the login in every screenshot it keeps, and removes phone numbers from the log. The names of the team stay readable in shots of a running minigame, your nickname may be among them: have a look before you share one.

## APC Settings

**Platform**
- An Android emulator or phone (ADB), with the official CN, Bilibili or JP client.
- Or no emulator at all: the official web cloud game, or Bilibili cloud gaming (scan a code with the phone app). Log in on the cloud game page on the left.
- An idle cloud session is closed, so it does not use up your play time ("Exit Cloud Session When Idle").

**Running unattended**
- Starts the game, waits for resource updates, and restarts after 04:00 to claim the monthly card and the sign-in.
- Skips story dialogues, and revives the team when everyone is down in the open world.

**Error Handling**
- Unknown dialogs are only left by close, cancel or back. APC never confirms them and never presses a button with a price.
- Forced guides on the first visit of a feature: steps that only open, close, switch or select are answered. Steps that spend, sell, buy, deliver an order, pull or start a fight are left to you, the task is paused and the message quotes the guide; or set it to take the game's own skip after 3 minutes (off by default).
- A stuck task first goes back to the main screen. If that fails, the game is restarted and the task tried again.
- A task that keeps failing is paused alone (30 minutes, 2 hours, then until 04:00) while the others go on. Shops, Special Exchange, World Shops and Character Affinity spend currency, so they are not retried and rest until 04:00 at once.
- Only when a lost connection, a black picture or maintenance cuts one of them off, it runs once more: it looks at the limits left first, buys nothing twice and counts what was spent.
- Running the task by hand or updating APC ends the pause.
- If a system window (such as the question about notifications) is in front of the game at its start, APC waits up to 2 minutes for your answer, then restarts the game once. If the window is there again, it waits another 2 minutes, then stops and tells you. It never answers for you.
- During game maintenance APC waits and goes on by itself afterwards. When the game asks for an update it is restarted. If a new version has to be installed, you are told, and APC goes on once it is there.
- In the queue of the web cloud game APC waits as long as the queue moves, at most 3 hours.
- If the game reports abnormal behaviour of the client or a ban, APC stops at once and tells you. It does not restart or try again, nor start by itself after a restart of the computer or container. Look at your account before you start it again.
- If you open the game on your phone, APC does not throw you out at once: by default it logs in again after 30 minutes and tells you when. It can also stop until you start it. If the computer restarts or APC is updated during the wait, it logs in at once.
- APC only stops when several tasks fail in a row or when it needs you, and then says why and what to do. If a newer version is out, it tells you to update first.
- With "Enable Exception Handling" off, it stops at the first error.

**Taking Turns**
- Exploration, gathering, field chests, particles, the map stroll, kibo farming and the side quests have no fixed end. They take turns once everything else is done. "Share of World Exploration" sets how much more time exploration gets.
- The main story comes last.
- When you press stop, these tasks and the main story finish only the step they are at (one spot, one fight) instead of the rest of their time, and go on after the next start. Other tasks run to their end first.

**Notifications** (nothing is sent until you choose a Channel)
- Bark, ServerChan, PushPlus, WeCom, DingTalk, Lark, Telegram, Discord and ntfy. Start sends a test message.
- Five kinds of messages, each with its own switch: APC Stopped, Task Paused / Maintenance, Needs You (the kibo box is full, a mine at home has no kibo; at most once a day), Special Kibo and Daily Report.
- The key stays on your computer.

**Daily Report**
- At the "Hour" you set (22 by default), the log gets the day's activity, runs, income and spending, and what was not done and why. It can be sent to your phone too. Start shows it at any time.
- It also names what waits for you: a full kibo box, duelists APC cannot beat, steps of side quests you have to do, events that are not open yet and locked goods the event shop saves for.

## Daily & Rewards

**Daily Activity, Battle Pass**
- Claims quests, activity chests, battle pass experience and level rewards.
- The 5-star 灵子 selector box of level 30 is left to you. With "Choose the battle pass 灵子" on, APC picks for the class most of your team has.

**Freebies**
- Mail, sign-in, journey record, events, codex survey, achievements and free shop packs, each with a switch.
- Checks the letters at the Pami Post and sends you a message when one reports a special kibo.
- Only takes what is free and never taps a price. The 5-star 灵子 selector box at 300 journey points is left to you.

**Gift Codes** (off by default)
- Redeems the public codes that ship with APC while they are valid ("Public Codes"), and the ones you enter.
- Each code is submitted only once. APC does not look for codes online.

## Commissions & Challenges

**How it fights**
- Cleared commissions use the game's own auto battle. Where there is none, APC fights by hand with your characters' skills.
- By default it plays the highest difficulty your team wins. After a loss it goes one lower and remembers that, until the team is stronger or 14 days have passed.

**Daily Commissions**
- "Stage" is automatic by default: it farms what your growth plan lacks most. You can also fix one stage.
- "Chest Multiplier" is up to 3x by default: the same stamina with fewer fights.
- Double-drop events come first. Each week it also does the runs the battle pass asks for.
- It keeps stamina for Weekly Remnant while that has rewards left this week.
- "Keep Stamina" and "Max Runs per Day" set limits.

**Event Stages (祖灵战歌)**
- New stages first (the first claim costs no stamina), then stamina for the 6 bonus claims of the day, then Daily Commissions.
- Claims the rewards for stars and clears. A stage your team loses is remembered, and the highest one it wins is played instead.
- "Event Stages" can be switched off, or set to put the rest of the stamina into the event too.

**Event Training Sims** (花会缘结之约, 刃鸣！狩猎盛典！; still being tested, off by default)
- Plays run after run to its ending: training, rest, outings, guild, hunts, shop, story options and the fights of the trials. It costs no stamina.
- Every step is chosen by numbers: the gain on the screen, the chance to fail, the stamina and what is missing for the goal, with data from the game. It never confirms a dialog it does not know.
- Missing endings first, then missions and rewards, and one go at the endless trial with a high score. Between runs it upgrades the supporters with the items of the event.
- You can pick one of the two events, all endings only or a certain ending, and limit the time of a turn. The game keeps a run that is not finished, the next turn goes on with it.
- An event that asks for a part of the story first waits, and the daily report says so. With "Unlock Events Early" on, APC opens it with the game's 提前体验, which changes the order of the story.
- If the page that opens is not the one of the event, nothing on it is clicked, you get a message and the next try is tomorrow.

**Stamina Potions**
- Expiring potions (凝萃原初水滴) are used before they run out.
- Normal potions (原初水滴) are not used by default. You can allow them when stamina is short and set how many to keep.

**Weekly Remnant, Crisis**
- Weekly Remnant claims its 3 rewards a week, with the boss chosen by the growth plan.
- Crisis plays the highest tier the team wins, stages not cleared yet first. In 10 stages the way between the waves is not proven yet (such as 外围清扫): auto leaves them out and the daily report says so, choose one by hand to try it. Turn on "First Clears of Lower Tiers" to do those of the lower tiers too.
- Crisis uses up its keys within the week by default. To save keys, set "Use of the Keys" to fixed runs.

**Main Quest Clears, Training**
- Finishes first clears and three stars of main quest stages, and the training lessons. Neither costs stamina.
- Stages far above your team's level wait, and lessons APC cannot do are skipped.

**Sunset Echoes (日渡尘影)** (off by default)
- Plays stage by stage, fills in missing stars and claims the rewards. Costs no stamina.
- Some stages need two teams. Run Team Setup once and APC builds the second one without touching your growth squads. Otherwise it uses the preset teams set under "Two Teams".
- Stops for the day after 3 fights without a gain ("Tries Without a Gain").

**Trial of the Stars** (off by default)
- Plays each trial once your level allows it, which unlocks higher map levels. Costs no stamina.
- The game raises the map level afterwards. By default APC sets it back.

**Field Elites** (off by default)
- Fights as many as the daily, weekly and battle pass quests need. "Extra Elites a Day" adds more.
- "Weaken and Catch Boss" is off by default. When on, catchable bosses are weakened and caught.
- Does not fight when the whole team is low on health, and uses no revive items.

**Element Particle Sweep** (off by default)
- Defeats camps of wild kibo for element particles, the scarcest element first. It can also farm only what the growth plan still lacks, or the elements and target amount you choose.
- Turn on "Elites as well" to fight elites too (off by default): up to six times a day each, one gives about as much as six camps.
- Leaves camps alone where the big map marks a special kibo nearby. If the icon of one shows on the way, the settings under [Special Kibo](#special-kibo) decide.
- By default the three highest-level characters fight, and your own squad is put back afterwards ("Use the combat squad").

## Homestead

APC visits the homestead every few hours ("Run interval", 4 by default) and does the following in one trip. Each part has its own switch.

**Collect and Farm**
- Collects everything. Plants what orders and cooking need first, then fills the fields by "Filler crops".
- Buys missing seeds with 闪亮的硬币 (homestead coins), within "Seed spending a day" and keeping "Coins to keep".
- "Buy out the daily seed packs" is off by default.

**Fruit trees**
- Buys the fruit tree seeds that are sold only once and plants them on 良田.
- If no 良田 is free, it only clears ripe ordinary crops by default, and never a fruit tree.

**Cultivate fields** (off by default)
- Expands the homestead, cultivates fields, and places finished buildings and totems.
- Uses free ground only. It never moves or puts away what you placed.

**Food table, Kibo labour**
- Refills the table by what the working kibo eat, only with the "Foods to use".
- Sends the best idle kibo to work that lacks hands. Kibo in squads, on the ranch or used as mounts stay where they are.
- When all places are taken, nobody is swapped by default. "Balance the work types" and "Swap in better kibo (trial)" are up to you.
- A mine or other gathering building without a kibo is reported in the log once a day. The other home tasks check while they pass the building list; only what they missed by midday is looked up separately.

**Ranch**
- Free places get kibo that make the materials you lack.
- "Replace kibo on the ranch" decides who may be swapped on a full ranch. By default only kibo APC put there.
- Kibo listed under "Kept kibo" are never taken off, whatever the setting.

**Insights, Totems, Forge**
- Spends insight points every day.
- Buys the 10 totems at 5000 闪亮的硬币 each. "Upgrade totems" is off by default and also needs "Cultivate fields".
- Forges 5 pieces of gear a week for the battle pass.

**Order board, Make order goods**
- Hands in orders that are ready and makes what the others lack, the quickest first.
- Orders that cannot be done within a week are replaced with the free refreshes.
- With materials to spare, it tops up star-link cards to the target stock and makes the mount saddles you do not have.
- Processed goods in stock are used for orders too. If you save them for buildings, switch "Make order goods" off.

**Cooking pot, Mill, Hatchery**
- The pot cooks the chosen recipe up to the target stock. The mill makes the flour and salt cooking needs, then grinds spare crops, keeping "Crops kept" of each.
- The hatchery starts with species your codex lacks, then those best at homestead work. Each egg takes the cheapest white, green or blue card, and at least 20 of each kind are kept.

**Homestead coin guide** (off by default)
- Plants, mills and produces to earn homestead coins with gold dishes instead.
- "Sell boosted finished goods" is a switch of its own, off by default, and only works in this mode.

**Homestead loop mode** (in development, off by default)
- Only a "Dry run" for now: after each homestead task the log says how long each building runs and what it will lack first. It also counts the hours buildings stood still each day, and what orders and sales paid.
- It also names a mine without a kibo and what that costs a day. The daily report shows the real income beside the planned one.
- It clicks and spends nothing. The homestead tasks and the coin guide run as before.

**Sell the goods only for sale** (off by default)
- Sells mutated crops that cannot be eaten. Does not need the coin guide.

## Open World

**Open-World Collectibles** (off by default)
- Collects Astraxiom, Wumi, books, scenic points, facilities, world bosses, puzzles, kibo eggs and field chests to raise each region's exploration. "Categories" decides which.
- By default it finishes the regions with the least left first. It can also start with the least explored region, or follow the regions and order you choose.
- World bosses missing from your codex are caught, the others defeated. "World Boss Strategy" can be set to never use cards.
- Bosses that need main story progress are left for later. The region card on the overview names the quest they wait for.
- Building facilities uses your wood, ore and similar materials. A facility you lack materials for is skipped.
- If the game shows a region as incomplete, APC goes back for what it missed.

**Exploration challenges and minigames**
- Part of the exploration: played from easy to hard for three stars once the other collectibles are done. To leave them out, set "Exploration Challenge & Minigame Mode" to Disabled.
- Still being improved, some games and spots cannot be won yet. A spot lost 3 times in a row waits for a better solution in an APC update. Those with fights are also tried again when your 星识等级 goes up.
- For challenges with fights, the three highest-level characters step in and your squad is put back afterwards.
- 守护稻草人 (scarecrow) is left out for now: the current way to play it has never won.

**Mount Auto-Feed**
- Puts dishes into the snack bag of a hungry mount. When the dishes run out, raw ingredients are not used by default.

**Astraxiom Offering**
- Offers newly collected Astraxiom and claims the level rewards.

**Field Chests** (off by default)
- Opens every chest in the chosen regions by default. With "Open All Field Chests" off, it stops at 10 a week.
- "Daily Respawns Only" checks only the spots that refill every day.

**Open-World Gathering** (off by default)
- Gathers what you choose, by default building materials and wild kibo eggs. What your orders lack is a choice too.

**Activate Teleports** (off by default)
- Walks to teleports that are not active yet and activates them.

**Exploration Calibration & Region Reset** (run by hand)
- Checks APC's records against the exploration shown in the game, or clears a region's records so it is scanned again. Your game progress is not touched.

## Kibo

### Special Kibo

- When an off-color, flash or star-color kibo is within 35 m, the game shows a coloured kibo icon with its distance. Every open-world task watches for it while walking and fighting, and stops attacking when it shows.
- For each of the three you choose "Catch it" (default), "Only notify" or "Stop and wait for me". "Catch it" walks there, throws star-link cards only, never attacks, then goes on with the task.
- Close by and in a fight the icon gives way to the word SPECIAL above the kibo. APC knows both, and throws only while it sees one of them above the crosshair, so that no good card goes to an ordinary kibo next to it. It keeps trying while the kibo is there, for up to 7 minutes or down to the cards you keep.
- You can set which cards to use and how many of each to keep. The 幻彩 card is never used. One that flies too high to reach is only reported to you, with distance and direction.
- During a boss fight the game hides the icon, and it shows again afterwards. When farming a boss, APC waits a few seconds after each one, looks again, and deals with a special kibo first.
- For rare kibo (珍迹) the default is "Only notify". "Weaken, then catch" looks at the success rate first and throws at once if it is high enough; only if not, it hits the kibo lightly. It can die this way, and then it is gone.
- A flash kibo most likely shows its plain name, so the name does not give it away. "Enemies that cannot be told apart" decides what to do, for every fight in the open world.
- "Fight as usual" (default): attacks when nothing looks special. The chance of hitting such a flash kibo is below 0.1%.
- "Strict": attacks only enemies the game data says can never be special, or camps where APC got on the mount and looked first without the icon showing (no guarantee). The price: Field Elites are skipped all day, the particle sweep takes about 20 s more per camp, and many story fights, chests, puzzles and minigames are skipped.
- Minigames that need strikes are begun only after such a look at the place, and left if the icon shows.
- One exception: while APC leaves, the game's own auto battle may hit what stands next to you.

**Kibo Catching**
- By default it fills codex gaps: species you lack come first, and those you own but are known never to have star-linked (the exploration panel counts only star-linked ones). 20 a week, spread over the days.
- "Targeted Species / Boss Farm" keeps catching one species and its evolution line (e.g. 森彩灵蝶). Wild ones are only caught with cards, never attacked. Bosses have to be weakened first.
- With "Farm Action" set to "Shiny hunt", the four butterfly species are cleared when they are surely plain, so they respawn. Everything else is caught with cards.
- "Card Reserve" of each card is kept. Catching stops when cards run short or the kibo box is full.
- From a special boss APC retreats at once and tells you. It can also be set to throw cards only.

**Kibo Collection** (off by default)
- Star-links every species once, then up to five of each (the first five pay 星识经验). For the exploration panel alone, set Catches per Species to 1.
- Hatched or evolved kibo do not count as star-linked. The first run reads the count of each species from the codex, about 10 seconds each.
- Goes first where the most species never star-linked are for the least travel. On the way it only hits back at enemies it can confirm as ordinary.
- Keeps 20 cards of each kind by default. Once done it stays home; what is left and why is in the log.
- Leaves out species that are only a world boss, and 珍迹 kibo.

**Rare Kibo (珍迹)**
- Looks every day whether the big map tells of a 珍迹 kibo (星云伊欧 in 新芽山谷, 绒心布里尼 in 弗利斯城邦, new on Mondays and Thursdays) and sends you one message when there is one.
- With "When One Appears" set to "Look for it" it goes from place to place, the ones near a teleport first. What it does with a kibo it finds is set in [Special Kibo](#special-kibo). It stops looking once the two of the week are caught.

**Kibo Duel**
- Challenges duelists you have not beaten, claims region level rewards and does the daily and weekly duels.
- A duelist who beat you twice waits until your deck is stronger or a week has passed. With nobody left to beat, APC starts a duel and gives up, which counts too.
- You can pick the region to challenge first; the others follow when nobody is left to beat there.
- When the next region level opens with a side quest 强者对决, APC plays that quest (not proven in the live game yet). The dialogues of these quests are skipped, their answers included. What it cannot do is in the daily report, with what is left for you.

**Kibo Box Organizer** (off by default)
- Looks through every box once a week and lists the 20 kibo most worth keeping in the log: why, and in which box, row and column.
- Locks kibo worth keeping: special ones, crowns, gold factors, high grades in the recommended stats, and training partners for the kibo you use. It never unlocks any.
- "Auto Release" is off by default. You can preview only, release when nearly full or release every run, and set the highest grade, how many of a species stay and the most per run. After a change of settings the first run only lists.
- Kibo that are locked, special, valuable, in use, still planned or not read clearly are never released, whatever the settings.

**Kibo Codex**
- Reads the codex every week. Hatching, catching and the shops use it to fill gaps.

**Kibo Skill Survey** (off by default)
- Casts kibo skills in a commission without spending stamina, for the codex cast tasks and their 尤尼.
- Uses the empty squad you choose and switches back to your own afterwards.

## Growth & Planning

**Growth Plan**
- Works out what your team still needs and how many days that takes. Daily Commissions, Weekly Remnant and the shops go by it. It only reads and spends nothing.
- Plans the current team by default, or up to four characters you choose.
- "Plan the better squad" is off by default. With it on, materials are also gathered for the characters Team Setup suggests raising.

**Open Boxes**
- Opens all random and fixed boxes.
- Select boxes stay closed by default, because the choice is final. Set to "By plan", they are opened for what you lack. Boxes that offer a character or gear are never opened.

**Growth** (off by default, spends experience items and 尤尼)
- Levels one character, one 灵子 and one kibo a day for the activity quests, then raises the characters and kibo of the team that lag behind.
- Gear, 灵子 and 星赐 have their own switches, all off by default. 星赐 gives the runes of the current rank only. With "Team 临阶" also on, a character with all five runes rises to the next rank, its reward is claimed and the next runes follow. This cannot be undone and spends 尤尼 and boss materials. Ranks after VI also take boss materials, spent only with "临阶 with Boss Materials" on.
- Gear is raised in the order guides advise: weapon, earring and ring of the damage dealer and the rings of the others first, the rest later. Pieces the recommended set will replace are not raised all the way. The growth plan gathers materials in the same order.
- Always keeps the amounts you set.

**Kibo Plan**
- Lists which kibo to catch and raise next and what that takes. It only calculates.

**Kibo growth** (off by default, spends 尤尼 and growth items)
- Does 源脉, factor fruits and factor mutation for your battle kibo by the plan, keeping at least 200,000 尤尼.
- "Evolve" is off by default because it cannot be undone.
- Never does potential training, because that uses up the partner kibo.

**Character Affinity**
- Claims affinity rewards and gives gifts to the characters who like them.
- Buys missing gifts with 闪亮的硬币, at most 80,000 a week and keeping 100,000. Switch "Buy gifts" off to spend nothing.

## Shops

**Shops**
- Visits 危机讨伐, 日渡尘影, 星轨兑换 and 闪亮奇珍 every day, each with its own switch and classes to buy.
- Gacha tickets first, then goods with a purchase limit in the order you set.
- 闪亮奇珍 spends at most 50,000 闪亮的硬币 a week by default (tickets not counted) and keeps 20,000. The weekly 原初水滴 is bought here with coins. Goods that are sold out are remembered until their limit refreshes (daily, weekly, monthly or never), so the shop is not searched for them every day. After a change of the shop settings, or an update that changed the shops, it is read in full again.
- The event shop (星光商店) spends the event's 流光棱片 in the order you set, and you can name goods it should buy before all others. On the first day it buys only the goods you named and lists the rest, so you can still change the order. It saves for the next goods it cannot pay yet, except in the last two days. If it cannot read how many of some goods are left, it buys nothing that comes after them that day. It does not wait for locked goods, unless you put them first: then it keeps the 流光棱片 and tells you once what unlocks them.
- Never buys goods without a limit, vehicles or the 幻彩 star-link card.
- If a purchase cannot be confirmed, it looks at the page once more. If that does not tell either, nothing is counted and the next visit checks it before buying.

**Special Exchange**
- Trades 精致的贝壳 (shells) for limited goods every week. "Shells to keep" sets a reserve.

**World Shops** (off by default)
- Walks to the town shops and the travelling merchant and buys limited goods with 尤尼, after setting aside what growth needs.
- Homestead materials and experience items are only bought when you lack them. Purple accessories and books are not bought by default.

## Main Story

**Main Story** (in development, off by default)
- Advances the main story in idle time: only when no other task is due, and it gives way after the step at hand.
- Follows the quest like a player, talks, fights and hands items in. Scenes are skipped by default, or played with the game's AUTO.
- A step it cannot do (story dungeons, puzzles, lost fights, missing items) is left after a try or two. "Progress" names the step and what to do by hand, and you get a message.
- Once you have done that step, or tick "Try Again", it goes on.
- Does not change your team.

**Side Quests** (in development, off by default)
- Advances the 长路余音 side quests you have accepted, first those it can finish by itself, then by reward.
- Hands in what a quest asks for when it is in the bag. Missing items and steps it cannot do (photos, kibo duels, story dungeons) leave a screenshot and are tried again the next day.
- A quest without progress in 3 tries waits for the next day too.
- World Trials are handled by their own task.

## Tools

Press Start and they run once.

- **One-Click Presets**: Casual Dailies, Full-Auto Farming and Overnight Shiny Hunter. "Preview Only" lists what would change. Accounts, notifications and spending settings are never touched, and Growth is not switched on.
- **Team Setup**: builds the two strongest squads at your characters' present levels and picks a kibo for each member. Squad 1 fights by default ("Active squad"). If raising someone would make a better squad, the log only tells you whom. You can enter your own lineup, change the kibo only, preview, or restore the last kibo. Kibo at work in the homestead are left there by default.
- **Game Settings Calibration**: sets graphics, minimap and so on the way APC needs them. Runs by itself at the first login on a new device.
- **Device check**: checks connection, resolution and screenshot speed, and tells you what to change.
- **Full-map Stroll**: rides across the maps, notes chests and tells you about special kibo. It gathers and opens nothing and only fights back when attacked. With its switch on, it runs once when APC is idle.
- **Feedback Pack**: packs the log, error records and changed settings into a zip without your UID and keys. Nothing is uploaded, you send it yourself.

## Interface

- "Now running" on the overview shows the current task, its step and what comes next. If APC stopped by itself, it says why and what to do.
- The dashboard shows stamina, activity, currencies and progress.
- Desktop apps for Windows, macOS and Linux, a web mode and Docker. APC updates itself.
- Settings can be exported and imported when you change computers, without accounts and keys.
