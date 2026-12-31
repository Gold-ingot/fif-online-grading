# fif-online-grading（考试评价一体化平台主观题批阅 Skill）

**开发：JF Energy（北方民族大学能源化学工程专业教研室 · GitHub [@Gold-ingot](https://github.com/Gold-ingot)）**

适用于**讯飞考试评价一体化平台（网上阅卷，如 `fif.nmu.edu.cn`）**的 AI 主观题批阅与复核 Skill。
**默认使用宿主自带的内置浏览器**：不需要电脑另外安装 Chrome/Edge，不需要配置调试端口，不需要重新打开第二个浏览器登录。

## 推荐使用环境

- **建议优先使用「豆包工作」（Doubao Work）进行批阅**，模型选择 **`kimi k3.2 flash`**。
  - 豆包工作的内置浏览器桥接已在本平台真实大批量阅卷中验证，稳定支持最小化窗口连续工作。
- 使用 **WorkBuddy** 也可以：Skill 支持通过 WorkBuddy 内置浏览器（`Runtime.evaluate`）注入同一套页面内批处理模块执行；批卷过程不调用截图，最小化窗口不中断（详见 `references/workbuddy-browser.md`）。

## 个人贡献说明

本 Skill 的核心教学成果与规则体系——按采分点打标规则（满分 `√`＋分值、未满 `半对`＋实得分值、0 分 `×`＋短评）、给分理由与短评紧贴得分组规范、核心字错与笔误判定口径（失去本意的错别字该点减半、1:1 原图放大笔画核验、拿不准交人工审核）、七阶段教师把关流程（评分规则先审、初步评分离线预览、试做 3–5 份确认、人工停点、白名单授权改分）、平台页面内批处理与多重分数闭合校验机制，均由 **JF Energy** 在真实网上阅卷实践中提出、设计并主导验证，AI 辅助工程代码实现与跨平台封装。

- **个人标识**：JF Energy（拼音首字母＋能源方向标识）
- **归属账号**：GitHub [@Gold-ingot](https://github.com/Gold-ingot)
- **所属单位**：北方民族大学能源化学工程专业教研室
- **贡献归属核验**：本仓库及全部提交记录均归属于本人控制的 GitHub 账号 `@Gold-ingot`；仓库 `Insights → Contributors`（贡献者统计）客观记录该账号的个人提交与代码贡献占比。如需向学院、教研室或第三方证明个人成果归属，可通过本人现场登录该 GitHub 账号或出示贡献者统计页核验。

---

## 一、安装：直接交给 Agent 自己装（推荐，最省心）

您不需要会 Git，也不需要手动下载压缩包。只要把 **GitHub 地址** 发给对应的 Agent，让它自己安装即可。

### 方式 1：复制下面这段话直接发给您的 Agent（最省事）

> **把下面方框里的文字原样复制，发给您正在使用的豆包工作或 WorkBuddy：**

```text
请帮我安装这个网上阅卷 Skill：https://github.com/Gold-ingot/fif-online-grading
要求由你自己完成安装，不需要我手动下载：
1. 下载仓库根目录的安装脚本 install.py（地址 https://raw.githubusercontent.com/Gold-ingot/fif-online-grading/main/install.py）保存到本地临时目录；
2. 用 Python 运行 install.py，并把 --dest 指向你当前环境的“用户技能根目录”（装完应该形如 <技能根目录>/fif-online-grading/SKILL.md，确保不会多套一层目录）：
   - 如果你运行在豆包工作（Doubao Work）：使用你的技能根目录中以 .user_skills 结尾的那个目录作为 --dest（例如 .../agent_mode/workspace/.user_skills）；
   - 如果你运行在 WorkBuddy：优先传 --dest "$HOME/.workbuddy/skills"（若是 WorkBuddy Code/CLI 也可选 "$HOME/.codebuddy/skills" 或共享目录 "$HOME/.agents/skills"）；
   - 如果你运行在 DeepSeek Harness：传 --dest "$HOME/.dsh/skills" 或 "$HOME/.agents/skills"。
3. 安装脚本会自动从 GitHub 拉取最新代码，只把 SKILL.md、scripts、references、assets 四项装进技能目录（自动剔除仓库说明和多余打包文件）。
4. 装完后请用 python -B 运行技能目录下 note_planner.py、render_review.py、audit_rules.py 的 --self-test 做一次离线自检，并告诉我安装路径和怎么触发它。如果自检提示缺 pillow 或 numpy，先问我是否要运行 pip 安装。
```

### 方式 2：给 Agent 的一行极简指令（懂命令的 Agent 一句话搞定）

也可以直接对 Agent 说：

> 帮我执行：先用 Python 从 `https://raw.githubusercontent.com/Gold-ingot/fif-online-grading/main/install.py` 下载 `install.py` 到临时目录，然后运行 `python -B install.py --host workbuddy`（WorkBuddy）或 `python -B install.py --dest "<你的 .user_skills 目录>"`（豆包工作）完成自安装。

### 方式 3：手动上传 zip（WorkBuddy 桌面版备用）

如果某个 WorkBuddy 版本只支持在界面里点按钮导入 zip，可以下载仓库内 `packages/fif-online-grading-workbuddy.zip`，然后在 WorkBuddy 点击 **专家·技能·连接器 → 技能 → 添加技能 → 上传技能** 选中它即可。

> **安装后怎么触发**：新开一个会话，直接说“我要在考试评价一体化平台网上阅卷，先给你评分规则”即可自动触发；在 WorkBuddy Code 里也可以输入 `/fif-online-grading` 手动调用。若安装后当前旧会话没看到新技能，新开一个会话即可。

---

## 二、这个 Skill 做什么

把 **通用评分规则 + 教师全程把关流程 + 实战验证过的批处理与审计脚本** 打包在一起：

- **七阶段受控流程 + 三个人工停点**（前期严格停下等老师，后期批量连续自动跑）：
  1. 老师上传评分规则 → AI 先审核采分点颗粒度、分值闭合与半分档位是否合理（**停点①**，老师确认）；
  2. 只读拉取全部 1:1 干净手写原图和初始服务端批注快照（永不覆盖原始快照）；
  3. 纯离线逐份生成初步建议评分（卷面原文、给分/扣分描述、√ / × / 半对 坐标与短评文案），自动排版短评位置并生成预览图；
  4. 汇总初步评分与《疑难待裁决清单》请老师审核（**停点②**，老师拍板后形成冻结方案）；
  5. 先线上试做 3–5 份给老师看效果（**停点③**），确认后由页面内自跑批任务连续推送（非阻塞、最小化窗口不中断、幂等跳过已完成项）；
  6. 从服务端重新拉取最新快照做机器审计与本地回执图目检，输出去重台账。
- **通用标注口径**（不绑定具体题目或学科）：
  - 满分才打 `rightfd`（√）并写简短给分理由；扣了部分分（哪怕 +0.5 / +1.5）一律打 `halffd`（半对）配实得分值并写“得分依据＋扣分原因”；0 分点打 `wrongfd`（×）不配分值配紧邻短评。
  - 错别字按**是否失去本意**区分：失去本意的错别字该点减半给分；必须看 1:1 原图放大笔画，不凭缩略图判草书、不盲信初评，**拿不准的一律交人工审核**。
- **改分双保险**：默认只改批注不改分；所有代码路径强制校验**改分白名单**（未授权改分在代码层直接拦截，即使宿主 Agent 开启了完全访问权限也不会误改分）。获准改分走“先序列化批注 → 无事件设置分数框 value → 保存回读”两步法。

## 三、使用前准备

- 电脑装有 **Python 3**。
- 离线排版与回执图脚本需要 `Pillow` 和 `numpy`（若缺库，Agent 会征得您同意后运行 `python -m pip install pillow numpy` 安装；页面内批注写入核心本身不需要第三方 Python 库）。
- WorkBuddy 使用内置浏览器时需处于**标准模式**，且已在内置浏览器中登录学校阅卷平台。

## 四、仓库结构

```text
install.py                      # Agent 一键自安装脚本（纯 Python 标准库，自动下载干净 Skill）
SKILL.md                        # 通用版主文件（内置浏览器为默认首选）
references/
  grading-rules.md              # 通用批阅规则、留档策略、各阶段审核表模板
  workbuddy-browser.md          # WorkBuddy 内置浏览器适配与最小化不中断操作手册
  platform-tech.md              # 平台字段/改分原理/防坑（第 8 节为可选外部 CDP 备用模式）
scripts/
  bridge_repl.js / push_core.js # 豆包内置浏览器桥与单份构建/保存/核验
  page_batch_runner.js          # 双平台共用：页面内自跑批处理与只读快照核心
  make_wb_exprs.py              # 为 WorkBuddy Runtime.evaluate 预生成纯 ASCII 零转义指令
  note_planner.py               # 短评净白位置求解与模拟预览
  render_review.py              # 网格/放大/原图拼图/服务端批注合成回执图（替代运行时截图）
  audit_rules.py                # 全量服务端快照机器审计
  cdp_client.py / cdp_grader.py # （可选备用）外部本地 CDP 驱动器
assets/
  default_templates.json        # 平台原生批注 HTML 模板
packages/                       # WorkBuddy 手动上传技能专用 zip（自动安装无需用到它）
```

## 五、隐私与安全说明

- 仓库内不包含任何真实学生姓名、答卷图片、考试批次 ID、Cookie 或令牌。
- 运行时生成的原图、快照、批注结果与台账均保存在您本地电脑上；本地合成的回执图包含学生手写卷面内容，请勿上传到公开仓库。
