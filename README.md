# classics-ocr-proofread · 古籍 OCR 讹字后校

[![ci](https://github.com/Littlefish1122-png/classics-ocr-proofread/actions/workflows/ci.yml/badge.svg)](https://github.com/Littlefish1122-png/classics-ocr-proofread/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-blue)](https://www.python.org/)

**20 条规则，零依赖，先报告、再按需 fix。** 对 OCR / 机械转写后的中文古籍做字形层后校：有锚点的确定性讹字才自动改，形近混淆降为「待核」，缺字/编码残留只标注。每条命中带行、列、偏移、规则号、原文与替换值，保护「乾」及人名、本字与合法简写。

## Before / After

```
原文：戊巳属土，甲巳之年丙作首；乂云四柱，诗日：格最真。
修订：戊己属土，甲己之年丙作首；又云四柱，诗曰：格最真。

原文：寅午戍，辰戍丑未，酉戍亥，三戍，戊戍，壬戍。
修订：寅午戌，辰戌丑未，酉戌亥，三戌，戊戌，壬戌。

原文：甲午、己已、丙寅；已巳林木依附庚寅。
修订：甲午、己巳、丙寅；己巳林木依附庚寅。

以下合法内容绝不改：
  日禄归时：甲寅、乙卯、丙巳、丁午、戊巳、己午、庚申、辛酉、壬亥、癸子。
  将军镇戍边，谪戍十五年，戍卒守关。
  五行大义曰：乂用三德，从作乂，乂时旸若。
  乾隆十五年乾造：王昺、沈㴶、焦竑、林廷㭿；橐籥、亶、尪。
  盖日月照临之宫，则日月星辰不能变。
```

## 快速开始

```bash
# 1. 扫描（只读，不改原文）
python scripts/rule_engine.py scan 文本.txt --report report.json

# 2. 按底本选 profile：default 通用（19 条）/ siku 四库本（20 条，启用异体归正）
python scripts/rule_engine.py profiles
python scripts/rule_engine.py scan 三命通会_四库本.txt --profile siku --report report.json

# 3. 应用 fix（只改确定性规则，输出可逆报告）
python scripts/rule_engine.py fix 文本.txt -o 修订.txt --report changes.json
python scripts/rule_engine.py fix 三命通会_四库本.txt -o 修订.txt --profile siku --report changes.json

# 4. 卷首说明区默认整区跳过；需要时加 --include-front-matter 关闭跳过

# 5. 自证
python scripts/rule_engine.py check-rules   # 20/20 规则例子，default 19 条 / siku 20 条
python scripts/self_check.py                # 33 项
python bench_ocr_proofread.py               # 注入式评测（≥1000 处注入 × 双 profile）
```

## 三种动作

| 动作 | 含义 | 是否改写 | 条数 | 典型规则 |
|---|---|---|---:|---|
| `fix` | 有锚点的确定性替换 | 是（带偏移报告） | 11 | 戊巳→戊己、甲巳→甲己、锚定戍→戌、己已/已巳→己巳、㫑→助、缵/纉、诗日→诗曰、异体归正（仅 `siku`） |
| `review` | 待核候选，给候选字 | 否 | 3 | 己午/已午（巳午 / 己日午时 / 己未 三义）、赢疾/赢弱→疑羸、未锚定的戍→戌或戊 |
| `flag` | 缺字/污损/编码残留 | 否（只标不补） | 6 | `??`、单 `?`、`□▯◻▢■`、汉字间拉丁残留（`易o噬嗑`）、U+FFFD、私用区字符 |

## 两个按底本/按文档生效的开关

### 1. 异体归正按底本开（profile）

| profile | 规则数 | 说明 |
|---|---:|---|
| `default`（默认） | 19 | 不启用 `VAR-001`；周易正义的 `彊`、五行大义的 `徳` 属版本用字，不动 |
| `siku`（四库本） | 20 | 额外启用 `VAR-001`（26 字异体归正表：㸔→看、㑹→会、夀→寿…） |

### 2. 卷首说明区整区跳过

文件开头至首个 8 个以上 `-`/`─`/`—` 的分隔行之间，若含 `【` 元数据标记且不超过 80 行，视为卷首说明区（【撰者】【解题】【底本】【字形】【体例】…）：`scan` 与 `fix` 默认跳过（不扫描、不改写），需要时用 `--include-front-matter` 关闭跳过。
它跳过的是整理者写在书前的说明文字，如四库本里「异体字（㸔、㑹、夀、寳、歩 等）另以 zhconv 与手工表归正」不是在说正文讹字。

## 为什么这样定规则（反例会说话）

- **`戊巳` 不能全局转 `戊己`**：〈三命通会·日禄归时〉「戊巳、己午、壬亥」是「戊日巳时」的合法简写；「壬日戊巳时」又疑为「戊申」之讹。故 `戊巳→戊己` 带 skip（后不接「时」、上下文无「日禄归时」），`己午/已午` 一律 `review`。
- **`戍` 只锚定改**：四库本 82 处「戍」中 42 处邻天干地支/「三」→ 自动改「戌」；「谪戍/镇戍边」skip；余 23 处进 `REV-003` 待核。
- **日/曰 不做全局规则**：「则日」「盖日」「又日」「或日」「论日」多为合法（则日月无光、盖日主、又日干…），只收「诗/断/诀/赋…日」这类语义封闭引首。
- **缺字一律不补**：`??`、`?`、`□`、`A|` 只输出 flag 与行列号，留待对校本或字形图。
- **不设「干支非法配对」规则**：实测所谓「非法」多为合法并列（庚辛申酉、甲乙寅卯、丙丁己午）。

## 语料实测（1,279,491 字，default profile）

| 文件 | 字数 | 卷首跳过 | fix | review | flag |
|---|---:|---:|---:|---:|---:|
| 三命通会_四库本 | 462,490 | 543 | 363 | 80 | 2 |
| 三命通会_通行本 | 310,372 | 786 | 100 | 32 | 26 |
| 五行大义 | 80,362 | 347 | 2 | 0 | 0 |
| 周易_经传 | 46,436 | 361 | 0 | 0 | 0 |
| 周易正义 | 288,017 | 349 | 0 | 0 | 67 |
| 渊海子平 | 61,328 | 341 | 0 | 0 | 2 |
| 滴天髓 | 17,607 | 353 | 1 | 0 | 0 |
| 灵棋经 | 12,879 | 344 | 0 | 0 | 1 |
| **合计** | **1,279,491** | — | **466** | **112** | **98** |

`siku` profile 额外启用 VAR-001：合计 fix 483（+17：五行大义 5、周易正义 12；四库本 5 处异体例字在卷首说明区，已跳过）。

## 注入式评测（Benchmark）

干净底本 `tests/fixtures/bench_base.txt`（default/siku 均 0 命中，含合法例外）；同长度注入可控讹字，逐偏移对齐 ground truth，每 profile 注入 ≥1000 处：

| profile | 注入 | TP | FN | FP | Precision | Recall | F1 | fix 还原 | 全文逐字节还原 | 干净对照 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---:|
| default | 1008 | 1008 | 0 | 0 | 100% | 100% | 100% | 798/798 | 是 | 0 |
| siku | 1034 | 1034 | 0 | 0 | 100% | 100% | 100% | 924/924 | 是 | 0 |

可视化：`docs/benchmark.html`（`docs/index.html` 同内容）。说明：这是受控注入评测，检验规则覆盖与零误伤，不代表开放语料绝对准确率；真实语料观测见上表与规则文档。

## 自检与 CI

- `scripts/self_check.py`：**33 项**，覆盖规则表结构、每条规则 hit/miss 例子、profile 启用/关闭与未知 profile 报错、卷首说明区边界与跳过、正例全覆盖、负例零误报、负例 fix 逐字节不变、保护字零改动、合法用法保留、review/flag 只标不改、行列号、fix 幂等。
- CI：2 OS（Ubuntu / Windows）× 3 Python（3.10 / 3.12 / 3.13）自检 + 注入评测 + CLI 冒烟（profile 与卷首说明区）+ 打包结构校验。

## 边界

- 真实古籍讹字远多于 20 条规则；未覆盖的（其他异体、脱文、倒文）不会报，宁漏不误。
- `VAR-001` 仅 26 字且在 `default` 下不启用。
- `review` / `flag` 必须人工或对校本确认；`fix` 输出请复核 diff。
- 不做校勘、不补缺字、不做断句标点、不改「乾」与人名、本字。
- 纯标准库、不联网、Python 3.9+；Windows 控制台自动 UTF-8 输出。

## 目录结构

```
classics-ocr-proofread/
├── SKILL.md                    # 技能说明（工作流/不变量/资源索引）
├── assets/rules.json           # 20 条规则表 + profile + 卷首说明区配置
├── scripts/
│   ├── rule_engine.py          # 规则引擎 + CLI（scan/fix/profiles/check-rules）
│   └── self_check.py           # 33 项自检
├── tests/fixtures/             # sample_positive / sample_negative / bench_base
├── bench_ocr_proofread.py      # 注入式评测 + HTML 报告生成
├── bench_result.json
├── docs/
│   ├── rules.md                # 规则设计、语料实测依据、反例、取舍
│   ├── benchmark.html          # 可视化评测报告
│   └── index.html              # Pages 入口（同 benchmark）
└── .github/workflows/ci.yml
```

## License

MIT
