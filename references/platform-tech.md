# 平台桥接与写入防坑技术参考（platform-tech.md）

> 说明：使用 **WorkBuddy 内置浏览器**（默认推荐）时，请直接阅读 `references/workbuddy-browser.md`，**不需要**使用本文第 8 节的外部 CDP 浏览器模式；本文第 8 节仅作外部 CDP 备用方案保留。

本文件在**阶段 0（环境接入）、阶段 2（拉取原图与快照）、阶段 5（线上试做/批量推送）和阶段 6（服务端回读核验）** 前阅读。

## 目录
- [1. 前置：浏览器操作规范与 iframe 结构](#1-前置浏览器操作规范与-iframe-结构)
- [2. 一行加载桥与核心库](#2-一行加载桥与核心库)
- [3. pg API 参考](#3-pg-api-参考)
- [4. markContent 字段与坐标换算](#4-markcontent-字段与坐标换算)
- [5. 改分两步法原理（严禁颠倒顺序）](#5-改分两步法原理严禁颠倒顺序)
- [6. 弹窗与悬浮对话框铁律](#6-弹窗与悬浮对话框铁律)
- [7. 常见异常与幂等恢复速查](#7-常见异常与幂等恢复速查)
- [8. 外部 CDP 本地驱动器模式（可选备用，默认不启用）](#8-外部-cdp-本地驱动器模式可选备用默认不启用)

---

## 1. 前置：浏览器操作规范与 iframe 结构

- 操作内置浏览器必须使用 `omni_device_use`。**首次使用前先用 `Read` 完整读取 `browser-operator/SKILL.md`**（路径通常在工作区 `.skills/browser-operator/SKILL.md`）。
- REPL 硬规则（违反会直接报声明冲突或作用域错误）：
  - 外层单元格代码**严禁** `let` / `const` / `var` 声明，统一用直接赋值（如 `tab = ...`）或挂载到 `globalThis`。
  - 页面 DOM 访问放在 `tab.evaluate(source)` 的字符串参数内，`source` 中必须有显式 `return`。
  - 入口 `listTabs` / `getTab` / `screenshot` 会自动展示，需自行过滤后用 `await gcu.write(...)` 输出。
- **阅卷应用位于 iframe 中**（通常 iframe `id="myIframe"`，其 `contentWindow.PersonalMarkingSingleton` 存在）。顶层 `document` 找不到 `PersonalMarkingSingleton`、`CommonUtil` 和 `img.topic-img`。
- `pg.mwRun` 自动定位含 `PersonalMarkingSingleton` 或 `img.topic-img` 的同源 iframe，向该 iframe 的 `contentDocument` 注入 `<script>` 在**主世界**执行，再通过 `data-pg-resp-*` 属性轮询取回 Promise 结果（因此页面里的 jQuery、`CommonUtil`、`PersonalMarkingSingleton` 都能正常访问）。

## 2. 一行加载桥与核心库

在 `omni_device_use` 的 `code` 中执行以下代码完成初始化（不改动任何线上数据）：

```js
// pgDir：本 SKILL.md 所在目录的绝对路径（由 AI 根据实际加载的 SKILL.md 路径填入）
pgDir = '请填入本 SKILL.md 所在目录的绝对路径';
globalThis.__PG_SKILL_DIR = String(pgDir).replace(/\\/g, '/');
pgFs = globalThis.fsMod || require('fs');
// 若 tab 尚未绑定到阅卷页：先用 listTabs 找到 fif.nmu.edu.cn 阅卷标签页 id 后绑定
// tab = await gcu.getTab('<tabId>', {browserId: 'bib'});
// 注意：首次在新会话打开标签页需遵守 browser-operator 的入口规则
eval(pgFs.readFileSync(globalThis.__PG_SKILL_DIR + '/scripts/bridge_repl.js', 'utf8'));
pg.setTab(tab);
eval(pgFs.readFileSync(globalThis.__PG_SKILL_DIR + '/scripts/push_core.js', 'utf8'));
envInfo = await pg.checkEnv();
await gcu.write(envInfo);
```

确认 `envInfo` 返回 `hasPMS: true`、`hasCommonUtil: true`、`hasSaveBtn: true` 即桥已连通。换标签页后调用 `pg.setTab(新tab对象)` 更新绑定。

## 3. pg API 参考

所有方法均在 `globalThis.pg` 上：

| 方法 | 参数与默认值 | 返回 | 说明 |
| --- | --- | --- | --- |
| `pg.setTab(t)` | `t` 为标签页句柄 | `boolean` | 绑定/切换阅卷标签页 |
| `pg.mwRun(fn, args, timeoutMs)` | `fn` 函数，`args` 数组，`timeoutMs` 默认 25000 | 函数返回值 | 主世界执行 `fn(...args)`，支持 async |
| `pg.eval(code, timeoutMs)` | `code` 字符串（含 `return`） | 代码返回值 | 执行代码字符串，页面抛错时自动 throw |
| `pg.checkEnv()` | 无 | `{hasPMS, recId, uc, W, H, topicScore, annCount, markingPaperId...}` | 只读环境自检 |
| `pg.loadMarked(recId, timeoutMs)` | `recId` | `loadMarked` 接口返回 JSON | **只读**服务端拉取，内置 12 秒防挂起超时 |
| `pg.openPaper(recId, timeoutMs)` | `recId` | `{matched: true, info}` | 走 `CommonUtil.RemarkingBack` 打开指定卷并等待图片加载完 |
| `pg.pushBuildOnly(item, tpls)` | `item`（见下），`tpls` 可省略（自动用 `pg.tpls`） | `{W, H, preScore, smSum, spots, counts, expect, overflow, preProblems}` | 清旧标→建原生批注→`CommonUtil.saveTopicMark()` 序列化，**不保存** |
| `pg.saveVerify(recId, expect, W, H)` | 前一步返回的 `expect`、`W`、`H` | `{ok, problems, totalScore, smSum, dialogs...}` | 点 `#bnt_save`、自动点“继续重阅”、收集其他弹窗文案、`loadMarked` 回读逐项核验 |
| `pg.pushOne(item, opts)` | `opts: {allowScoreChange: false, forceSetScore: false, tpls}` | `{ok, problems, scoreChanged, totalScore, smSum, ...}` | 完整单份推送（含未授权改分自动拦截） |
| `pg.pushBatchIdempotent(items, opts)` | `items` 数组，`opts` 同上（可加 `skipIfScoreMatches: true`） | 结果数组（单项失败不中断整批） | 顺序逐份推送；开启 `skipIfScoreMatches` 时服务端已达目标分则跳过 |
| `pg.parseMc(mcRaw, W, H)` | `markContent` 字符串或数组 | 自然像素 `{t, c, x, y, w, h}` 数组 | 供本地渲染与脚本处理使用 |

**`item` 字段**：`{recId, score, plan: [{type, x, y, spot, note, notePos}], uc?, name?, W?, H?, maxNoteUnits?}`。
`W`、`H` 省略时自动从页面当前 `img.topic-img` 的 `naturalWidth/Height` 读取（建议显式传与离线预览一致的 `W, H`）。

**批量推送安全节奏**：
- 每批控制在 **8–11 份**以内，使用 `omni_device_use` 时把 `timeout_ms` 设为足够大（如 115000–180000），或在单批内逐份 `pg.pushOne` 并把进度写到本地 JSON 防中断丢失。
- 遇到中断或超时，**先用 `pg.loadMarked(recId)` 查服务端真实状态**，已达标则跳过，未达标再重推（幂等），绝不盲目重放写操作。

## 4. markContent 字段与坐标换算

服务端 `topicInfo.trace.markContent` 是 JSON 字符串，解析后为数组，每个元素字段为：

- `type`：`rightfd`（全对√） / `halffd`（半对） / `wrongfd`（×） / `spotMark`（分值） / `edit`（短评框）。
- `content`：`spotMark` 和 `edit` 的文字内容（如 `"+1.5"`、短评文字），图标为 `""`。
- **`x, y, w, h`**：相对题图容器的**百分比数值**（例如 `"22.75"` 表示 `22.75%`，**字段名是 `w, h` 不是 `width, height`**）。
- 自然像素换算：`px = Number(m.x) / 100 * W`，`pw = Number(m.w) / 100 * W`。
- 写 DOM 时用 `el.style.left = (px / W * 100).toFixed(3) + '%'`，`top` 同理。
- 微调已有 DOM 位置时用 `el.offsetLeft / el.offsetTop` 做增量修正，**不要 `parseFloat(el.style.left)`**（新建节点空串会导致 `NaN%`，浏览器忽略后坐标变 0）。
- **`trace.id` 不等于 `recId`**：`trace.id` 是 trace 自身的记录 ID。拉取接口要用的 `recId` 是 `PersonalMarkingSingleton.topicInfo.item.id` 或任务列表中的记录 `id`。

## 5. 改分两步法原理（严禁颠倒顺序）

平台在分数框 `input[name="topicTxt"]` 上绑定了 `keyup/change` 处理器：一旦触发，会**清空页面上所有 `spotMark` 分值节点**（分值为空导致 `spotSum=0 != score`，提交失败或分数丢失分值标注）。

因此改分必须严格按以下顺序（`pg.pushOne` 已内置此逻辑）：
1. **先构建并序列化**：`pg.pushBuildOnly` 内部调用 `CommonUtil.saveTopicMark()`，把所有图标与 `spotMark` 分值写入平台内部序列化状态并确认 `smSum == 目标分`、`overflow` 为空。
2. **再无事件改分数框**：只执行 `ts.value = '4.0'; ts.setAttribute('value', '4.0');`，**绝不调用 `dispatchEvent(new Event('keyup'))` 或触发 jQuery `.change()`**。随后检查 DOM 里 `spotMark` 数量未减少。
3. **立即保存**：`pg.saveVerify` 点击 `#bnt_save` 并回读服务端确认 `trace.totalScore`、`markingScores` 与 `spotSum` 三者全部一致。

未获教师拍板授权时，调用 `pg.pushOne` 会保持默认 `allowScoreChange: false`，若检测到目标分与当前页面分不同会**主动拦截不保存**。

## 6. 弹窗与悬浮对话框铁律

- **重阅确认弹窗**：提交后若弹出“是否继续重阅？”，必须点击 **`继续重阅`**（不要点“正常阅卷”）。`pg.saveVerify` 已自动点击，并收集其他弹窗提示到 `dialogs` 字段供排障。
- **悬浮对话框（“待处理列表”“已阅记录/阅卷记录”等）**：
  - **绝不**点右上角 `×` 关闭；
  - **绝不**再次点击工具栏“待处理 / 已阅记录”按钮去切换关闭；
  - **绝不**拖出可视区；
  - 只能拖动标题栏或固定定位，停靠在窗口右下角空白处（提交分数按钮下方、卷面右侧），确保不遮挡提交分数按钮和卷面作答。
- 若需要手动关闭某个任务临时弹出的阻塞错误提示层（`.layui-layer` 错误弹窗导致脚本无法继续时），先截图记录错误文案，再只点该弹窗的“确定”按钮；日常列表悬浮框始终遵守上面的“不许关”纪律。

## 7. 常见异常与幂等恢复速查

| 现象 | 原因与正确处理 |
| --- | --- |
| `PersonalMarkingSingleton is not defined` / `CommonUtil is not defined` | 脚本跑在了顶层页面而非阅卷 iframe 里；改用 `pg.mwRun` / `pg.eval` 自动定位 iframe 主世界 |
| `pg.mwRun timeout` | 1) 先 `pg.loadMarked(recId)` 查服务端是否已保存成功，已存则跳过；2) 检查浏览器是否弹出阻塞式登录失效/异常层，先截图处理 |
| 保存后 `smSum == 0` 或分值缺失 | 在序列化前后触发了分数框 `keyup/change`；重开该卷（`pg.openPaper`），走 `pg.pushOne` 两步法 |
| 短评在提交前看没压字，重开却压邻组/溢出 | 平台重载忽略保存的 `w` 恢复默认宽 `216–258px`；排版时就要按默认宽做碰撞检测，短评控制在 14–16 字内 |
| PIL 预览图的半对图标和网页里看着不一样 | 本地 PIL 是简化示意画法；平台原生 `halffd` 使用 `halffd_red.svg`（带短横的红勾样式）。验收外观以浏览器真实截图/原生 `annotationtype` 为准 |
| 预览右缘被右侧打分面板挡住 | 对原图量出打分面板左缘自然坐标，在 `note_planner.py` 输入里传 `panelX`，短评右缘会自动限制在 `panelX - 8` 以内 |
| 位置偏移累加、重开错位 | 修改已存在节点时基于 `el.offsetLeft/offsetTop` 增量调整并配合 `getBoundingClientRect()` 闭环，每次调整后重新读回核验 |
| 浏览器工具报 `EXECUTION_UNCERTAIN` / 标签页隔离 | 停止对该 `tab` 的一切调用，按 `browser-operator` 规则新开标签页并重新走登录/导航入口，切勿重放未确认结果的提交 |

---

## 8. 外部 CDP 本地驱动器模式（可选备用，默认不启用）

当 Agent **没有豆包的 `omni_device_use` 工具**，但有 Bash / PowerShell / Shell 终端执行能力时使用本节。
本模式的全部脚本在 `scripts/cdp_client.py`（纯标准库 WebSocket + CDP 客户端）和 `scripts/cdp_grader.py`（阅卷驱动与批处理）中，**运行 CDP 驱动器本身不需要 pip 安装任何第三方库**（只有 `note_planner.py` 和 `render_review.py` 需要 `Pillow` 与 `numpy`）。

### 8.1 为什么最小化窗口不会中断（三层保证）
1. **独立专用浏览器**：脚本自动拉起 Chrome 或 Edge 的独立实例，使用独立 `user-data-dir`（默认 `~/.fif-grading-browser-profile`）保存阅卷平台登录态，并附带启动参数：
   `--disable-background-timer-throttling --disable-renderer-backgrounding --disable-backgrounding-occluded-windows`。
   该窗口与您日常上网的浏览器互不影响；它最小化后依然全速运行。
2. **所有计时和轮询都在 Python 进程里**：翻卷加载检测、保存后弹窗轮询、重试间隔全部用 Python 的 `time.sleep` 与系统时钟控制，**不使用网页内的 `setTimeout/setInterval` 做等待**，因此不受 Chrome 后台标签页定时器节流策略影响。
3. **整批一个本地进程跑到底**：`push-batch` 在一个 Python 进程内完成全部翻卷、构建、保存、回读、重试和写日志，**不需要 AI 每份卷发一次工具调用**。最小化 WorkBuddy 窗口不会暂停子进程。

### 8.2 命令清单（在终端执行，Windows 加 `-B` 防字节码缓存报错）
以下 `<skillDir>` 指 `SKILL.md` 所在目录的绝对路径；默认端口 `9222`，默认匹配 URL 子串 `fiftest`。

| 命令 | 作用与输出 |
| --- | --- |
| `python -B "<skillDir>/scripts/cdp_grader.py" ensure-browser` | 若 9222 已有开启调试的浏览器则复用，否则启动专用阅卷浏览器（打开学校阅卷入口）。返回 JSON `{launched, pid, reused, ...}`。可选 `--prefer edge`、`--profile-dir <目录>`、`--port <端口>` |
| `python -B "<skillDir>/scripts/cdp_grader.py" check` | 只读自检：返回 `{ok, env: {hasPMS, hasSaveBtn, recId, W, H, topicScore...}, pages: [...]}`。`ok=true` 表示已找到阅卷 iframe 和保存按钮 |
| `python -B "<skillDir>/scripts/cdp_grader.py" open --recid <recId>` | 在专用浏览器里打开指定试卷（试做后也可让老师直接切到该窗口看卷面） |
| `python -B "<skillDir>/scripts/cdp_grader.py" snapshot --recids-file recIds.json --log srv_snapshot.json` | **只读**批量拉取 `loadMarked` 保存为 `{recId: 响应JSON}` 快照文件（用于初始备份与阶段 6 审计）。`recIds.json` 为字符串数组；也可直接用 `--recids id1,id2,...` |
| `python -B "<skillDir>/scripts/cdp_grader.py" screenshot [--recid <recId>] --out shot.png` | 通过 CDP `Page.captureScreenshot` 截取专用浏览器真实画面存为 PNG（用于试做与改分卷原生复核，不依赖任何截图工具） |
| `python -B "<skillDir>/scripts/cdp_grader.py" push-batch --items pushItems.json --overrides score_overrides.json --online-keep online_keep.json --log push_batch_log.jsonl` | **整批无人值守推送**。结束写 `push_batch_log.jsonl.summary.json`。退出码 `0` = 全部成功（含跳过），`2` = 有失败项（见 summary 的 `failures`） |

若平台端口或标签页 URL 不含 `fiftest`（例如不同学校域名路径不同），给相关命令统一加上 `--match <当前阅卷页 URL 中的固定子串>`。

### 8.3 Python 内直接调用（用于试做 3–5 份或拉取任务列表）
```python
import sys
sys.path.insert(0, r"<skillDir>/scripts")  # 换成真实绝对路径
from cdp_grader import GraderBridge, run_push_batch, read_json_file

br = GraderBridge(port=9222, url_match="fiftest")
# 只读检查
print(br.check_env())
# 试做（未授权改分时第三个参数默认为 False，不会改分）：
# br.push_one(item, tpls, allow_score_change=False)
br.close()
```
在 CDP 模式下枚举任务列表/拿 `recId` 列表：通过 `br.mw_run` 在 iframe 主世界内调用平台页面自身的任务查询 AJAX 方法（`Request.sendPostRequest`）或直接读取页面任务列表 DOM，**先小样本测试返回结构**再全量拉取。

### 8.4 `push-batch` 的安全与断点续跑机制
- `--overrides`（推荐传 `score_overrides.json`）：白名单的 key 支持三种写法——`recId`、`题号_学号`（如 `"2_20240001"`）、`学号`；值可以是分数数字，也可以是 `{"score": 2.5, "reason": "..."}` 对象（程序自动取其中的 `score`）。**只有匹配到白名单的项才传 `allow_score_change=True`**，且若白名单分值与方案目标 `score` 不一致会直接拦截。
- `--online-keep`：JSON 字符串数组文件（元素可为 `recId`、`题号_学号` 或学号），命中的卷一律跳过不碰。
- **幂等跳过**：每份推送前会先 `load_marked` 查服务端，若分数、`spotSum`、各图标类型数量、短评数量均已等于目标状态，直接记录 `skippedAlready: true` 跳过。
- **超时与重试安全**：单份异常时最多重试 1 次；重试前先查服务端是否已落库（可能上次只是超时实际已成功）。每条结果写入 `--log`（JSONL）后**立即 flush + fsync 落盘**。
- 若中途 WorkBuddy 被退出或电脑断电，重新执行同一条 `push-batch` 命令即可：已达标的卷全部自动跳过，从未完成的继续推。

### 8.5 WorkBuddy 专属注意事项（权限与最小化）
1. **权限设置防卡弹窗**：WorkBuddy 默认权限模式下，执行本地 Python 脚本或跨目录写文件可能弹出“权限确认”框等待点击。
   - 可以在每次命令弹窗时允许；也可以在**进入阶段 5 批量连续阶段前**，请老师在输入框底部权限按钮处临时开启「允许完全访问」避免中途弹窗（官方说明开启后所有任务不再逐步确认，跑完可关回默认权限）。
   - 即使 WorkBuddy 开了允许完全访问，我们 `push-batch` 代码层的改分白名单硬校验仍然生效，不会放开未授权改分。
2. **后台任务与前台执行怎么选**：
   - WorkBuddy 交互桌面版支持终端工具的后台任务（`run_in_background: true`）。后台运行 `push-batch` 后，AI 只需隔一段时间用 Read 查看 `--log` 指定的 `.jsonl` 文件行数和 `.summary.json` 是否生成，确认进度正常即可，**不要反复高频打扰或中途 kill 进程**。
   - 如果 WorkBuddy 提示后台任务被禁用（如设置了 `CODEBUDDY_CODE_DISABLE_BACKGROUND_TASKS`），改用前台同步执行并给足超时时间即可——Python 子进程同样不受窗口最小化影响。
3. **首登与切页说明**：第一次执行 `ensure-browser` 后，弹出的专用浏览器窗口需要老师本人登录一次学校平台并进入网上阅卷界面（该平台登录态会保留在专用 profile 目录中，下次通常免登）。请老师在该窗口中选好本次要批的考试与题目任务，再运行 `check`。
4. **首次离线依赖检查**：若运行 `note_planner.py` 或 `render_review.py` 报 `ModuleNotFoundError: No module named 'PIL'` 或 `numpy`，先在终端运行一次 `python -m pip install pillow numpy`（CDP 推送脚本本身不需要这两个库）。
