# WorkBuddy 内置浏览器适配与执行手册（workbuddy-browser.md）

本文件在 **WorkBuddy 环境下使用内置浏览器批阅/复核试卷时必读**（WorkBuddy 默认首选本模式，不需要电脑上装 Chrome/Edge，也不需要配置调试端口）。

## 目录
- [1. 官方机制与三条硬约束](#1-官方机制与三条硬约束)
- [2. 为什么用“预生成表达式 + 页面内自跑批任务”](#2-为什么用预生成表达式--页面内自跑批任务)
- [3. 阶段 0：内置浏览器环境自检（只读）](#3-阶段-0内置浏览器环境自检只读)
- [4. 阶段 2 与阶段 6：非阻塞拉取精简快照并分批落盘](#4-阶段-2-与阶段-6非阻塞拉取精简快照并分批落盘)
- [5. 阶段 5：试做与正式批量（最小化不中断）](#5-阶段-5试做与正式批量最小化不中断)
- [6. 异常排查速查](#6-异常排查速查)

---

## 1. 官方机制与三条硬约束

以下结论依据 WorkBuddy 官方文档（`https://www.workbuddy.cn/docs/ide/User-guide/preview`）：

1. **前置条件**：
   - 浏览器自动化设置 `codingcopilot.browserAutomation` 需开启（IDE/WorkBuddy 默认开启）。
   - 当前对话必须处于**标准模式**：官方明确“计划模式与仅回答模式不提供浏览器操作工具”。若老师处于计划模式或仅回答模式，请提醒切换到标准模式后再开始。
   - 阅卷网页必须已经在 **WorkBuddy 内置浏览器**中打开并完成学校账号登录（登录态会在内置浏览器中保留）。
2. **脚本执行与禁用项**：
   - 官方支持让 AI 向内置浏览器发送 **CDP 指令 `Runtime.evaluate`** 执行 JS。
   - 官方禁用 `Page.navigate`、`Page.reload`、`Input.*` 这三类 CDP 命令——**本 Skill 不使用它们**：翻卷调用页面函数 `CommonUtil.RemarkingBack()`、保存与弹窗点击用 JS 的 `element.click()`，全部封装在 `Runtime.evaluate` 内部执行，完全合规。
3. **最小化与截图的铁律（直接关系最小化不中断）**：
   - 官方明确：“自动化可以在后台浏览器标签中执行，标签不必始终在前台；**截图时 IDE 窗口本身需可见，最小化或隐藏时可能失败**。”
   - 因此：**批卷连续执行阶段严禁调用任何截图工具**（不要调 `Page.captureScreenshot`、不要用 WorkBuddy 截图工具）！
   - 所有效果预览与回执复核统一改用本地 Python 脚本 `render_review.py` 在干净原图上绘制服务端回读的真实批注（`--mode srv-sheets`），再用 Read 工具查看生成的 JPG 图片。**服务端落库准确性由 `loadMarked` 回读核验保证，本地合成图负责视觉版式检查，两者均不依赖窗口是否可见。**
   - 若老师想肉眼看平台原生卷面，可用 `open` 指令把该卷切到前台显示（老师在电脑前时自行查看；看的时候窗口当然是打开的），但脚本本身仍不截图。

## 2. 为什么用“预生成表达式 + 页面内自跑批任务”

- **零转义出错**：JS 源码与中文批注 JSON 均由 `scripts/make_wb_exprs.py` 用 base64 编码成纯 ASCII 表达式，页面端用 `TextDecoder` 解码。AI 只需原样传递生成的字符串，不手写、不拼接、不转义。
- **同步毫秒级返回，不碰单次工具超时**：所有 `Runtime.evaluate` 调用都是不带 `awaitPromise` 的同步 IIFE（顶层无 `return`），在几十毫秒内返回。启动批量时 `startBatch` 只负责把任务挂到 `window.top.__FIF_PG` 并立即返回 `{started: true}`，**真正的循环在页面内部自己跑**。
- **外层只做轻量查询**：AI 每隔 15–30 秒用一次极小的 `Runtime.evaluate` 查询进度（返回内容不到 200 字节）。即使两次查询间隔较长，页面内的批处理循环也一直在跑。
- **改分白名单硬保护在页面代码内**：`startBatch` 内部只给命中 `overrides` 白名单且白名单分等于目标分的项目放行改分，其余一律拦截。

## 3. 阶段 0：内置浏览器环境自检（只读）

### 3.1 找到内置浏览器的 CDP / evaluate 工具
在当前会话可用工具列表中找到 WorkBuddy 内置浏览器提供的以下任一类工具（不同版本名字可能不同，以实际工具列表和 schema 为准）：
- CDP 命令执行类工具：入参接收 `{ method, params }`（或 `method` + `params` 两个参数），方法名填 `Runtime.evaluate`；
- 浏览器 JS 执行类工具：入参接收 `expression`（或 `script` / `code`）字符串。

若列表里找不到任何浏览器工具：请老师检查 `codingcopilot.browserAutomation` 设置是否开启、当前是否为**标准模式**，并确认已在右侧边栏/内置浏览器中打开了网页。

### 3.2 生成并执行 `install` 指令
1. 终端运行（Windows 加 `-B`）：
   `python -B "<skillDir>/scripts/make_wb_exprs.py" static --out wb_calls`
   会生成 `wb_calls/install.json`、`check_env.json`、`poll_progress.json`、`fetch_results.json`、`poll_snapshot.json`。
2. 用 Read 工具读取 `wb_calls/install.json`，原样调用第 3.1 步找到的工具：
   - 工具若收 `{method, params}` → 直接传文件里的 `"method"` 和 `"params"`；
   - 工具若只收一个脚本字符串参数 → 取文件里的 `params.expression` 原样传入（**一个字节都不要改**）。
3. **识别一次返回值外壳（unwrap）**：不同工具对 `Runtime.evaluate` 返回值包装层数不同，通常逃不出这三种之一：
   - 直接就是结果对象：`{ ok: true, installed: true, env: {...} }`
   - 包一层 value：`{ result: { value: { ok: true, ... } } }` 或 `{ value: { ok: true, ... } }`
   - 完整 CDP 返回：`{ result: { result: { value: { ok: true, ... } } } }`（或 JSON 字符串套 `value`）
   **第一次先用打印/解析确定剥到哪一层能拿到含 `ok` 字段的 dict**，后续所有调用统一按该层剥取并写进你的临时 Python 辅助脚本（见 3.3）。
4. `install.json` 返回 `ok: true`、`installed: true` 且 `env.hasPMS`、`env.hasSaveBtn` 为 true，即内置浏览器桥已连通。

### 3.3 写一个本地小辅助脚本调用内置浏览器工具（强烈推荐）
为了减少 AI 每次手工剥返回外壳出错，**若 WorkBuddy 的 `Runtime.evaluate` 是 MCP 工具而非本地命令，则每次由 AI 调工具后把 `expression` 和原样返回结果交给一个本地 Python 小脚本处理即可**；更简单的方式是：AI 每次执行以下固定三步循环（很轻量）：
1. Read 对应的 `wb_calls/xxx.json`（或新生成的 start/snapshot 指令文件）取 `params.expression`；
2. 调内置浏览器 `Runtime.evaluate` 工具；
3. 按第 3.2 步已确认的 unwrap 规则取出结果 dict，需要保存时用 Write 工具原样存成 JSON 文件（传给 Python 后续处理）。

## 4. 阶段 2 与阶段 6：非阻塞拉取精简快照并分批落盘

把 `recIds` 写入字符串数组文件 `recIds.json`，然后：

1. **启动快照**（非阻塞，立即返回）：
   `python -B "<skillDir>/scripts/make_wb_exprs.py" snapshot --recids recIds.json --out wb_calls/start_snap.json`
   按第 3.3 步执行 `start_snap.json`，确认返回 `{started: true}`（若返回 `snapshot_already_running` 说明已在跑，直接轮询即可）。
2. **轮询进度**：每隔 3–5 秒执行一次 `wb_calls/poll_snapshot.json`，直到返回 `finished: true`。检查 `errCount`：若有失败项可重新启动一次 `start_snap.json`（或记录缺失 recId 补拉）。
   - 等待间隔用终端 `python -c "import time; time.sleep(4)"` 或 PowerShell `Start-Sleep -Seconds 4`，不要用浏览器长定时器。
3. **分批取出（防止撑爆上下文）**：快照在页面里只存了精简三字段（`totalScore`、`markContent`、`markingScores`）。按每批 10 份取出并**立即落盘**：
   - 终端运行生成第 `N` 批指令（`--start` 依次为 `0, 10, 20...`）：
     `python -B "<skillDir>/scripts/make_wb_exprs.py" snap-chunk --start 0 --count 10 --out wb_calls/snap_chunk_0.json`
   - 执行该指令拿到 `{finished, start, items, nextStart, total}`，**马上用 Write 把 `items` 字典存为本地文件 `snap_chunks/chunk_000.json`**（不要攒在上下文里）。
4. **合并成本地快照文件**：用终端跑一个短 Python 脚本，把所有 `snap_chunks/chunk_*.json` 合并成一个 `{"recId": {totalScore, markContent, markingScores}, ...}` 字典存为 `srv_snapshot.json`（阶段 2 命名 `srv_snapshot_raw_初始.json` 并设只读；阶段 6 存新文件）。
   - 该格式可直接喂给 `audit_rules.py`：把每项转成 `{"key": "题号_学号", "q":..., "uc":..., "W":..., "H":..., "expectScore":..., "srv": 该recId对应的精简对象}` 即可（`audit_rules.py` 原生支持 `srv` 里直接放 `totalScore` 与 `markContent`）。`render_review.py --mode srv-sheets` 的每项也支持直接放 `"markContent"` 字段，从精简对象里取 `markContent` 填入即可。

## 5. 阶段 5：试做与正式批量（最小化不中断）

### 5.1 试做 3–5 份（人工停点 3）
1. 从冻结前方案挑出 3–5 份代表卷存成 `trial_items.json`，把老师批准的改分写入 `score_overrides.json`，线上定稿保护写入 `online_keep.json`（字符串数组）。
2. 生成试做启动指令：
   `python -B "<skillDir>/scripts/make_wb_exprs.py" start --items trial_items.json --overrides score_overrides.json --online-keep online_keep.json --out wb_calls/start_trial.json`
3. 调用内置浏览器工具执行 `start_trial.json` → 返回 `{started: true}`。
4. 每隔 8–10 秒执行一次 `poll_progress.json` 直到 `finished: true`（通常几分钟内跑完）。
5. 执行 `fetch_results.json` 取得完整 `{summary, results}`，**立即用 Write 存成 `trial_results.json`**。核对每份的 `ok`（`problems` 应为空），把失败项如实报告老师。
6. 生成**本地合成回执图**（不调浏览器截图！）：
   - 从 `srv_snapshot` 对应的最新 `markContent`（试做后页面 `loadMarked` 已回读，可直接重新用 `snapshot` 拉这几份 `recId` 获取最新回读数据，最准确）取 `markContent`，结合本地缓存的 1:1 干净原图写入 `render_items.json`（格式见 `render_review.py` 文档字符串）；
   - 运行 `python -B "<skillDir>/scripts/render_review.py" --mode srv-sheets --input render_items.json --outdir ./trial_srv_sheets`，把生成的 `srv_01.jpg` 用 Read 目检并展示给老师审阅。
   - 若老师还想看平台原生图标外观，告诉老师可以直接看 WorkBuddy 内置浏览器里的当前卷面（或老师自行切卷查看），由老师确认是否满意。
7. **停在停点 3，直到老师确认试做效果 OK 才进入批量。**

### 5.2 正式批量（最小化 WorkBuddy 窗口也不中断）
1. **批量前确认三件事**：
   - 老师已在停点 3 明确确认；
   - WorkBuddy 权限不会在连续执行中途弹窗卡死（提前处理好权限确认，必要时按老师意愿临时允许完全访问，跑完恢复）；
   - 电脑电源不睡眠、网络正常；老师知晓**批量未完成前不要刷新或关闭内置浏览器的阅卷标签页**（因为页面内自跑任务挂在该页面的内存里，刷新页面会终止当次循环——但已落库到服务端的卷不会丢，重跑同一指令会自动幂等跳过）。
2. **启动整批任务**：
   - 将全部冻结后的方案写入 `pushItems.json`，运行：
     `python -B "<skillDir>/scripts/make_wb_exprs.py" start --items pushItems.json --overrides score_overrides.json --online-keep online_keep.json --out wb_calls/start_full.json`
   - 执行 `start_full.json`（瞬间返回 `{started: true, total: N}`）。**从这一刻起，整个批处理就在页面内部自主连续运行**。
3. **最小化后的看护循环**：
   - 现在老师可以**最小化整个 WorkBuddy 窗口**去干别的工作（本循环不调用任何截图，页面内部用 `setTimeout` 推进翻卷与保存，最小化不会中断）。
   - AI 的看护动作极简且周期宽松：每隔 20–30 秒执行一次 `poll_progress.json`（每次间隔用终端 sleep），把每次返回的一小段 `{currentIndex, total, summary}` 用 Write/Edit 记到本地 `batch_progress.json`（只留最新进度即可），并在回复中简要汇报一次进度后结束本轮（或持续轮询直到 `finished: true`，视宿主会话模式而定——若平台支持后台定时/持续轮询则持续看到结束；若前台同步轮询，用循环 sleep + poll 直到结束，单次 PowerShell sleep 不要超过宿主命令超时上限）。
   - **判断结束的唯一依据**：`poll_progress.json` 返回 `finished: true`。然后执行 `fetch_results.json`，把结果存为 `batch_results.json`。
   - 若在中途发现任务被打断（例如老师不小心刷新了标签页），只需重新执行 `install.json` 再执行同一个 `start_full.json`：**`startBatch` 内置 `alreadyDoneOnServer` 幂等检查**，已经落库到服务端且分值与批注数量一致的卷会自动跳过（记入 `skippedAlready`），只继续推没完成的卷！

## 6. 异常排查速查

| 现象 | 处理 |
| --- | --- |
| `install` 返回 `ok:false` 或找不到 `PersonalMarkingSingleton` | 内置浏览器当前标签不是阅卷界面（可能还在学校门户或数据中心首页）。让老师在内置浏览器里点进具体的网上阅卷批阅界面后再运行 `install.json` |
| `Runtime.evaluate` 报 `SyntaxError: Illegal return statement` | 有调用时手工改写了表达式导致顶层出现 `return`。必须原样使用 `make_wb_exprs.py` 生成的表达式（本身是 `(function(){...})()`） |
| `Runtime.evaluate` 报 `Page.navigate` / `Input.* disabled` | 有人绕过脚本直接发了被禁的 CDP 命令。翻卷、点击一律由本 Skill 页面内 JS 完成，不要发原生 CDP 导航/鼠标命令 |
| 最小化窗口时工具报截图失败 / `screenshot` 失败 | 违反了“批卷阶段不调截图”铁律。跳过截图工具，改用 `render_review.py --mode srv-sheets` 本地回执图 |
| 批量跑到一半 WorkBuddy 标签页被刷新 | 页面内存里的当次循环被终止，但已保存到服务端的卷都在。重新 `install` + 重新执行同一个 `start_full.json` 即可幂等续跑 |
| 某份返回 `blocked-unauthorized-score-change` | 正常现象（保护机制生效）：该卷目标分与当前分不同但不在 `score_overrides.json` 里。把它列入清单报老师裁决，不要私自改 `overrides` |
