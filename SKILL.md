---
name: fif-online-grading
description: 在讯飞考试评价一体化平台（网上阅卷，如 fif.nmu.edu.cn）进行主观题规范批阅、复核与批注修正。优先使用宿主内置浏览器（兼容豆包工作与 WorkBuddy 的内置浏览器，无需外部 Chrome/Edge 或端口配置；连续批处理在页面内非阻塞自跑，批卷过程不截图，最小化窗口不中断），另保留可选外部 CDP 备用模式。当用户提到“网上阅卷”“考试评价一体化平台”“讯飞阅卷”“批改主观题/简答题/试卷批注”“检查√、半对、×和分值短评位置”“按评分规则给试卷打分或改分”“复查网上阅卷问题”时使用。内置受控七阶段流程（老师上传评分规则→审核评分点合理性→离线逐份初评建议并规划√/×/半对位置→汇总报老师审核→试做确认后批量推送→服务端全量回读审计），配套通用标注规则（满分√写给分理由、部分分打半对、失去本意的错别字减半分且拿不准交人工审核）、改分两步法脚本、墨迹避让短评排版与服务端快照审计工具。
---

# 考试评价一体化平台主观题批阅 Skill

> 开发：JF Energy（GitHub: @Gold-ingot｜北方民族大学能源化学工程专业教研室）

在讯飞考试评价一体化平台（网上阅卷）执行**可追溯、教师全程把关**的主观题批阅、复核与批注修正。
默认走**宿主内置浏览器**：豆包走 `omni_device_use`，WorkBuddy 走内置浏览器 `Runtime.evaluate`，两者共用同一套页面内批卷核心 `scripts/page_batch_runner.js` 与原生构建防坑逻辑。

## 绝对红线（任何情况下优先遵守）

1. **三个人工停点必须等老师确认**：阶段 1（审评分规则）、阶段 4（审初步评分）、阶段 5 开头（试做 3–5 份给老师看效果）为强制人工停点。未经老师明确同意，绝不进入下一阶段、绝不批量写入线上系统。阶段 1–4 全部是只读或本地离线计算。
2. **改分权只属于教师**：默认只改批注不改分。凡偏离初评/当前分的改分必须先报老师拍板并写入 `score_overrides.json` 白名单（台账记 `scoreOverrideByTeacher`）。代码层硬保护（`pg.pushOne` 的 `allowScoreChange` 与 `page_batch_runner.js` 的 `overrides` 校验）确保未在白名单内的改分一律拦截。
3. **字错看“是否失去本意”，拿不准交人工**：未失去本意的小笔误可容忍；失去本意的错别字该采分点减半分。必须看 1:1 原图局部放大，不凭缩略图判草书、不盲信初评；任何拿不准的字错一律列《疑难待裁决清单》交教师人工审核，AI 不自行拍板。
4. **保护线上人工定稿与隐私**：老师已在线上手工定稿的卷列入 `online_keep.json` 白名单，批量自动跳过；学生姓名学号仅在授权范围内使用。
5. **连续阶段最小化安全（WorkBuddy 特别重要）**：官方文档明确 WorkBuddy“截图时 IDE 窗口本身需可见，最小化或隐藏时可能失败”。因此**批卷连续执行阶段一律禁止调用浏览器截图工具**，统一用本地 Python 渲染回执图复核 + 服务端回读数据核验；页面内批任务自跑不依赖窗口可见。
6. **悬浮对话框纪律**：页面上的“待处理列表”“已阅记录/阅卷记录”等悬浮框绝不点 × 关闭、绝不点工具栏同名按钮切换关闭、绝不拖出可视区；只能拖到窗口右下角空白处（提交分数按钮下方、卷面右侧）。
7. **写操作幂等与防串卷**：保存前后核对 `topicInfo.item.id === recId`；超时或中断先查服务端是否已落库，绝不盲目重放。

## 运行模式选择（阶段 0 先定好）

- **模式 A：豆包工作环境（有 `omni_device_use`）** → 走内置浏览器桥 `scripts/bridge_repl.js`（含 `pg.installPageRunner` 页面内批处理与 `pg.pushOne` 单份调用），最小化豆包窗口不中断。
- **模式 B：WorkBuddy 环境（用内置浏览器，默认首选）** → **完整阅读并严格按 `references/workbuddy-browser.md` 执行**。用 `scripts/make_wb_exprs.py` 预生成 `Runtime.evaluate` 表达式注入 `page_batch_runner.js`，在页面内非阻塞自跑批任务；全程不截图。不需要 Chrome/Edge，不需要配置端口。
- **模式 C：外部本地 CDP 脚本模式（仅作可选备用，默认不启用）** → 仅当宿主内置浏览器不可用或老师明确要求时，才按 `references/platform-tech.md` 第 8 节用 `cdp_grader.py` 驱动本地 Chrome/Edge。

## 资源索引（按需读取/调用）

| 资源 | 何时使用 |
| --- | --- |
| `references/grading-rules.md` | **阶段 1、3、4、6 前必读**：通用批阅规则、截图/回执留档策略、各人工停点交付表模板、推送 JSON 格式 |
| `references/workbuddy-browser.md` | **模式 B（WorkBuddy 内置浏览器）全流程必读**：工具探测与 unwrap、零转义指令调用、快照分批落盘、最小化不中断细则 |
| `references/platform-tech.md` | 平台 `markContent` 字段（`x,y,w,h`）、改分两步法原理、悬浮框纪律、异常速查；第 8 节为可选外部 CDP 备用模式 |
| `scripts/bridge_repl.js` / `scripts/push_core.js` | 模式 A（豆包）REPL 桥与单份构建/保存/改分两步法核验库 |
| `scripts/page_batch_runner.js` | **双平台共用**：注入阅卷 iframe 主世界的页面内批处理库（非阻塞 `startBatch`、幂等跳过、白名单改分、非阻塞快照拉取） |
| `scripts/make_wb_exprs.py` | **模式 B 专用**：预生成纯 ASCII、无转义隐患的 `Runtime.evaluate` 指令 JSON（`install`/`start`/`poll`/`snapshot`/`open`） |
| `assets/default_templates.json` | 平台原生批注 HTML 模板（自动随启动指令注入，页面零批注也可克隆构建） |
| `scripts/note_planner.py` | 离线短评净白位置求解（墨迹避让 + 默认外框碰撞检测 + 紧贴归属约束）与模拟预览图渲染 |
| `scripts/render_review.py` | 离线生成网格定位图、1.5 倍以上局部放大图、干净原图拼图、**服务端真实批注合成回执图（替代运行时截图）** |
| `scripts/audit_rules.py` | 离线对服务端快照做机器审计（支持白名单 `overrides`、定稿保护 `onlineKeep`、满分小数 `allowedFullSpots`） |
| `scripts/cdp_client.py` / `scripts/cdp_grader.py` | 模式 C 可选外部 CDP 驱动器（默认不使用） |

脚本自测（离线；`cdp_grader.py --self-test` 会开临时测试浏览器，仅离线自测时跑）：
```powershell
python -B scripts/note_planner.py --self-test
python -B scripts/render_review.py --self-test
python -B scripts/audit_rules.py --self-test
```
> Windows 下建议所有 Python 命令加 `-B` 避免字节码缓存权限问题；复杂参数一律写 JSON 文件传递，不在 `python -c` 里混排中文与引号。

---

## 标准七阶段流程（严格顺序执行）

### 阶段 0：环境接入与基础映射（只读）
- **模式 A（豆包）**：先 `Read` `browser-operator/SKILL.md`。通过 `omni_device_use` 绑定已登录的阅卷标签页（`browserId: 'bib'`），执行桥初始化并确认连通：
  ```js
  pgDir = '本 SKILL.md 所在的绝对目录路径'; // 按实际加载的 SKILL.md 路径填入
  globalThis.__PG_SKILL_DIR = String(pgDir).replace(/\\/g, '/');
  pgFs = globalThis.fsMod || require('fs');
  eval(pgFs.readFileSync(globalThis.__PG_SKILL_DIR + '/scripts/bridge_repl.js', 'utf8'));
  pg.setTab(tab);
  eval(pgFs.readFileSync(globalThis.__PG_SKILL_DIR + '/scripts/push_core.js', 'utf8'));
  await gcu.write(await pg.checkEnv());
  ```
  确认 `hasPMS`、`hasCommonUtil`、`hasSaveBtn` 均为 `true`。可用 `pg.installPageRunner()` 做只读安装自检（仅定义函数，不启动批处理）。
- **模式 B（WorkBuddy）**：读取 `references/workbuddy-browser.md` 第 1–3 节，确认处于**标准模式**且内置浏览器已登录打开阅卷页面，生成并执行 `install.json` 完成桥自检。
- 共通要求：拿到各题 `recId ↔ 学号 ↔ 姓名 ↔ 题号` 映射存入 `manifest.json`（`trace.id` 不是 `recId`，必须取任务列表或 `PersonalMarkingSingleton.topicInfo.item.id`）。只读备份初评 Excel，绝不修改原文件。

### 阶段 1：老师上传评分规则 → 审核评分点合理性（人工停点 1）
1. 请老师提供评分标准文件（Word/PDF/Excel/图片或文字说明）。未提供前停在这里等待，不编造评分细则。
2. 阅读 `references/grading-rules.md`，审核总分与采分点闭合、最小步长（0.5 或 1 分）、高分值点是否混杂多个概念导致半分难判、可接受同义表述范围。
3. 向老师交付《评分点拆解与口径确认表》（模板见 `grading-rules.md` 6.1 节），确认通用标注规则是否沿用。
4. **停在停点 1，直到老师明确回复确认或修订后的评分口径。**

### 阶段 2：全量拉取原图、原始快照与初评记录（只读，不改线上）
1. 缓存每份试卷 **1:1 干净手写原图**（无红标原图，命名 `clean_Q{题号}_{学号}.jpg`），记录真实 `(W, H)`。
   - 模式 A：取 `img.topic-img` 原图 URL 用 `tab.download` 下载；模式 B：通过内置浏览器接口或页面 `Runtime.evaluate` 读取原图地址后下载到本地。
2. 任何写入前，全量拉取服务端原始批注与分数存为只读 `srv_snapshot_raw_初始.json`（**永不覆盖**）：
   - 模式 A：用 `pg.loadMarked` 或 `page_batch_runner` 快照；模式 B：按 `workbuddy-browser.md` 第 4 节非阻塞拉取精简快照并分批落盘。
3. 整理初评分数及给分/扣分描述供阶段 3 参考，但不盲信初评的手写识别结论。

### 阶段 3：离线逐份生成初步评分建议与打标位置方案（纯本地，不碰线上）
1. 逐份阅读 1:1 干净原图（`render_review.py --mode clean-sheets` 拼图阅读；疑难字处务必 `--mode zoom --box ... --scale 1.6` 放大原图核查；读坐标用 `--mode grid`）。
2. 按已确认评分标准逐份给出每个采分点的 `type`、`spot` 实得分值、卷面原文摘录、短评文案（≤15 字）与图标锚点自然像素坐标 `(x, y)`。
3. 运行 `note_planner.py` 自动求解短评 `notePos` 并生成模拟预览图：
   `python -B "<skillDir>/scripts/note_planner.py" --input plan_input.json --out solved.json --preview-dir ./prev`
   确保 `errors` 清零，并逐张查看 `previews` 图片目检通过（剔除压字、右缘越界方案）。
4. 按 `grading-rules.md` 6.2 节生成**初步评分汇总表**、**模拟预览图**与独立的**《疑难待裁决清单》**（附 1:1 局部放大图）。`pushItems` 只保存在本地。

### 阶段 4：汇总初步评分请老师审核（人工停点 2）
1. 向老师展示分数分布、与初评差异明细（附原因与卷面依据）、典型预览图与《疑难待裁决清单》。
2. 老师拍板后，将批准的改分写入 `score_overrides.json` 与台账 `scoreOverrideByTeacher`，把线上人工定稿卷写入 `online_keep.json`（字符串数组），形成冻结版 `pushItems.json`。
3. **停在停点 2，直到老师明确同意初步评分方案。**

### 阶段 5：线上试做 → 正式批量批阅与提交（连续阶段最小化不中断）
**1. 先试做 3–5 份（人工停点 3）**：
- 挑代表性试卷（满分、半对、改分卷各至少 1 份）推到线上真实保存。
- **验收方式**：模式 A 用 `pg.pushOne` 试做并可用 `tab.screenshot()` 截真实画面（豆包最小化不受影响）；**模式 B 严禁浏览器截图**，用 `page_batch_runner` 试做后用 `snapshot` 拉取最新服务端 `markContent`，再用 `render_review.py --mode srv-sheets` 生成**本地合成回执图**发给老师审阅（老师也可直接看 WorkBuddy 内置浏览器窗口里的原卷，但由老师自己看、脚本不截图）。
- **停在停点 3，直到老师确认线上效果满意才批量。**

**2. 正式批量推送（严格使用冻结方案，跳过 `onlineKeep`）**：
- **模式 A（豆包，两种任选，均支持最小化不中断）**：
  - 小批控制方式：每批 8–11 份在 REPL 中循环调用 `pg.pushOne(item, { allowScoreChange: 是否在白名单 })`，每批写 `push_log.json`；
  - 页面内自跑方式（更大批量更省心）：调用 `pg.installPageRunner()` 后 `pg.startBatchRunner(pushItems, { tpls: pg.tpls, overrides: ovMap, onlineKeep: keepArr })` 非阻塞启动，每隔 20–30 秒调用 `pg.getBatchProgress()` 查看进度（不要对同一任务重复 `startBatchRunner`），`finished` 后用 `pg.getBatchResults()` 取全部结果存档。
- **模式 B（WorkBuddy 内置浏览器）**：严格按 `references/workbuddy-browser.md` 第 5.2 节执行——先确认权限不卡弹窗与电源不睡眠，用 `make_wb_exprs.py start` 生成 `start_full.json` 启动页面内非阻塞任务，此后每 20–30 秒用极小的 `poll_progress.json` 查进度并记本地进度文件，**全程不调用截图**，直至 `finished: true` 后取 `fetch_results.json` 存为结果文件。若中途页面被意外刷新，重新 `install` 并启动同一批任务即可自动幂等跳过已完成项。
- 所有模式共同底线：只有命中 `score_overrides.json` 白名单且白名单分等于目标分的项目才允许改分；改分严格走“先序列化批注 → 无事件设分数框 value → 保存回读”两步法；出现超时先查服务端再决定重试。

### 阶段 6：全量独立回读审计、回执图目检与台账交付
1. **从服务端重新拉取全部目标试卷最新数据**（模式 A 用 `pg.loadMarked`；模式 B 用 `snapshot` 非阻塞分批拉取精简快照落盘），不要用本地旧缓存方案覆盖判断。整理为 `audit_rules.py` 输入（`items: [{key, q, uc, name, W, H, expectScore, srv}]` + `overrides` + `onlineKeep` + `allowedFullSpots`）。
2. 运行机器审计：
   `python -B "<skillDir>/scripts/audit_rules.py" --input srv_all_for_audit.json --out audit.json --md audit.md`
   `ERROR` 必须全部清零；`WARN` 结合采分点满分档位人工复核。
3. 用 `render_review.py --mode srv-sheets` 把服务端回读的**真实 `markContent`** 画到本地干净原图上逐张目检；可疑字回查 1:1 原图放大；需修位置的只调坐标不动分定点重推并回读。
4. 原生外观复核：模式 A 对改分卷与抽样卷真实重开截图；**模式 B 默认用本地合成回执图验收，确需原生外观时请老师在自己打开窗口时肉眼看确认，不在最小化批量过程中截图**。
5. 更新去重台账 `批阅复查记录.json`（键 `题号_学号`），保留初始快照与授权白名单在项目目录，向老师交付（豆包用 `present_files`；WorkBuddy 在工作区保存报告/台账并在回复中给出清晰完整文件路径清单），汇报分数分布、改分明细、修正项与仍需老师留意的边界项。
