---
name: 古籍 OCR 讹字后校
description: 古籍 OCR / 机械转写文本的讹字后校（classics-ocr-proofread）：按 20 条可解释规则表识别系统讹写（己巳互混、戊巳/甲巳、锚定戍→戌、乂云→又）、形近混淆待核（己午/羸弱/未锚定戍）、异体字归正（按底本 profile）、缺字与编码残留（?/??/□/拉丁残留/U+FFFD/私用区），输出带偏移的机器可读 JSON 报告并支持可逆 fix，保护「乾」及人名、本字与合法简写。当用户要求「古籍 OCR 校对」「识别讹字」「异体字归正」「缺字标注」「三命通会/五行大义等古籍文本后校」时使用。
agent_created: true
---

# 古籍 OCR 讹字后校（classics-ocr-proofread）

**宁可漏报，不可误报**：20 条规则，零依赖，先报告再按需 fix；不确定的一律只标不改。

## 核心工作流

1. **扫描（只读，不改原文）**
   ```bash
   python scripts/rule_engine.py scan 文本.txt --report report.json
   ```
   终端逐条打印 `行:列 [规则号 动作] 原文 -> 替换/候选`，JSON（schema `classics-ocr-proofread/1`）带 `line/col/offset/text/message`。

2. **按底本选 profile**
   | profile | 规则数 | 适用 | 说明 |
   |---|---|---|---|
   | `default`（默认） | 19 | 任何底本 | 不启用 `VAR-001` 异体归正；版本用字（如周易正义 `彊`）不动 |
   | `siku` | 20 | 四库本 | 额外启用 `VAR-001`（26 字异体归正表） |

   ```bash
   python scripts/rule_engine.py scan 三命通会_四库本.txt --profile siku --report r.json
   ```
   **不要**在非四库本底本上开 `siku`；反过来处理四库本要显式传 `--profile siku` 才会做异体归正。

3. **卷首说明区默认整区跳过**
   文件开头到首个 8 个以上 `-` 组成的分隔行、且含 `【` 的元数据区（【撰者】【底本】【字形】【体例】…）不是古籍正文，`scan`/`fix` 默认跳过。需要扫描说明区时加 `--include-front-matter`。

4. **确定后 fix（可逆，必出报告）**
   ```bash
   python scripts/rule_engine.py fix 文本.txt -o 修订.txt --report changes.json
   python scripts/rule_engine.py fix 三命通会_四库本.txt -o 修订.txt --profile siku --report changes.json
   ```
   只改 `fix` 规则；`review`/`flag` 原样保留在修订稿中，等待人工或对校本。改动前后保护字（乾/昺/㴶/竑/㭿/橐/籥/亶/尪）计数必须不变，否则 exit 2。

5. **三档结果怎么处理**
   - `fix`：直接应用，但请复核 diff；
   - `review`（待核）：己午/已午 → 巳午 / 己日午时 / 己未 三义并存；赢疾/赢弱 → 疑「羸」；未锚定的「戍」→ 疑「戌」或「戊」；**必须人工据上下文或对校本判定**；
   - `flag`：`??` / 单 `?` / `□` / 汉字间拉丁残留（如 `易o噬嗑`）/ U+FFFD / 私用区字符——**只标不补**，留待对校本或字形图。

6. **自证**
   ```bash
   python scripts/rule_engine.py profiles
   python scripts/rule_engine.py check-rules
   python scripts/self_check.py          # 33 项
   python bench_ocr_proofread.py         # 注入式评测（≥1000 处 × 双 profile）
   ```

## SQL 式速查：什么会被自动改、什么绝不改

**会自动改（带锚点）**：`乂/㐅云曰→又`、`〔乂〕→〔又〕`、`㫑→助`、`纉→缵`、`戊巳/戊已→戊己`（后不接「时」且非日禄归时语境）、`甲巳/甲已→甲己`（同）、`己已→己巳`、`已巳→己巳`、锚定 `戍→戌`（邻天干地支或「三」）、`诗/断/诀…日→曰`；`siku` 下再加 26 字异体归正。

**绝不改（硬约束）**：`乾 昺 㴶 竑 㭿 橐 籥 亶 尪`；合法「乂用三德 / 从作乂 / 乂时旸若」；〈日禄归时〉「戊巳、己午、壬亥」简写；「谪戍 / 镇戍边 / 戍卒」本义；「则日月 / 盖日主 / 又日干 / 或日时 / 论日主」；「赢余」；`○ ◇ 〔〕 　` 结构标记；任何缺字（不猜补）。

## 关键不变量（违反即返工）

- **宁漏勿误**：无锚点不改，不确定降级为 review/flag。
- **保护字不降反升**：fix 前后保护字计数一致由引擎强制检查。
- **卷首说明区不动**：说明区里的示例字（如「异体字（㸔、㑹…）」）不是正文讹字。
- **profile 按底本选**：默认 `default` 不跑异体归正；四库本才用 `--profile siku`。
- **偏移可追溯**：每条改动带行、列、offset、原文、替换值；报告为 `classics-ocr-proofread/1`。
- **review/flag 只标不改**：fix 输出里这些位置必须原样保留。
- **零依赖、Python 3.9+**：纯标准库，不联网；Windows 控制台自动 UTF-8 输出。

## 资源索引

| 类型 | 文件 | 何时读 |
|---|---|---|
| 规则表 | `assets/rules.json` | 增删规则、查证据/例子、改 profile 或卷首配置 |
| 规则设计文档 | `docs/rules.md` | 了解每条规则的语料实测依据、反例与已拍板取舍 |
| 规则引擎/CLI | `scripts/rule_engine.py` | 调用 scan/fix/profiles/check-rules，或改引擎 |
| 自检 | `scripts/self_check.py` | 改动后回归（33 项） |
| 注入评测 | `bench_ocr_proofread.py` | 生成 bench_result.json 与 docs/benchmark.html |
| 基准页 | `docs/benchmark.html` | 可视化评测结果（`docs/index.html` 同内容） |
| fixtures | `tests/fixtures/` | 正/负例样本、干净评测底本 |
| CI | `.github/workflows/ci.yml` | 2 OS × 3 Python 自检 + 注入评测 + CLI 冒烟 + 结构校验 |
