#!/usr/bin/env python3
"""注入式评测：在干净古籍底本上人工注入可控讹字，量化 precision / recall / F1。

做法：
  1. 取 tests/fixtures/bench_base.txt（干净底本，default/siku 两个 profile 下均 0 命中）；
  2. 按规则表定义注入（同长度替换，偏移不漂移），复制若干份直到注入数 >= --min-injections；
  3. 对注入文本跑 scan/fix，逐偏移与 ground truth 对齐；
  4. 输出 bench_result.json 与可视化 HTML（docs/benchmark.html）。

指标：
  - TP：注入点被同规则命中；FN：注入点漏检；FP：命中不落在任何注入点上；
  - 修复准确率：fix 规则注入点在 fix 后应还原为原字；
  - 全文还原：fix 输出与「仅还原 fix 注入、保留 review/flag 注入」的期望文本逐字节一致；
  - 干净对照：未注入底本扫描应为 0 命中。

用法：
    python bench_ocr_proofread.py [--min-injections 1000]
                                  [--out bench_result.json]
                                  [--html docs/benchmark.html]
"""
from __future__ import annotations

import argparse
import html
import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "scripts"))
import rule_engine as eng  # noqa: E402

BASE = ROOT / "tests" / "fixtures" / "bench_base.txt"

STEMS = "甲乙丙丁戊己庚辛壬癸"
BRANCHES = "子丑寅卯辰巳午未申酉戌亥"

# 异体归正注入表（clean -> corrupt），只列底本中实际出现的字
VAR_PAIRS = [
    ("看", "㸔"), ("会", "㑹"), ("寿", "夀"), ("宝", "寳"), ("步", "歩"),
    ("岁", "歳"), ("样", "様"), ("盖", "葢"), ("隐", "隠"), ("关", "闗"),
    ("德", "徳"), ("联", "聨"), ("胸", "胷"), ("青", "靑"), ("昔", "㫺"),
    ("貌", "㒵"), ("强", "彊"), ("略", "畧"), ("最", "㝡"), ("真", "眞"),
    ("点", "㸃"), ("旨", "㫖"), ("四", "罒"),
]

# 每条：rule 期望规则；action；clean 原串；corrupt 注入串；可选每字符/多选
# 说明：所有注入都是同长度替换，所以字符偏移在注入前后一致。
SIMPLE_SPECS = [
    # 系统讹写（fix）
    {"rule": "SYS-001", "clean": "又云", "corrupt": "乂云"},
    {"rule": "SYS-001", "clean": "又曰", "corrupt": "乂曰"},
    {"rule": "SYS-002", "clean": "〔又〕", "corrupt": "〔乂〕"},
    {"rule": "SYS-003", "clean": "助", "corrupt": "㫑"},
    {"rule": "SYS-004", "clean": "缵", "corrupt": "纉"},
    {"rule": "SYS-005", "clean": "戊己", "corrupt": "戊巳"},
    {"rule": "SYS-006", "clean": "甲己", "corrupt": "甲巳"},
    {"rule": "SYS-010", "clean": "诗曰", "corrupt": "诗日"},
    {"rule": "SYS-010", "clean": "断曰", "corrupt": "断日"},
    # 待核（review）
    {"rule": "REV-001", "clean": "巳午", "corrupt": "己午"},
    {"rule": "REV-002", "clean": "羸弱", "corrupt": "赢弱"},
    {"rule": "REV-003", "clean": "卯与戌合", "corrupt": "卯与戍合"},
    {"rule": "REV-003", "clean": "九月建戌", "corrupt": "九月建戍"},
    # 缺字与残留（flag）
    {"rule": "FLAG-001", "clean": "玄珠", "corrupt": "??"},
    {"rule": "FLAG-002", "clean": "以人事验之", "corrupt": "以人事?之"},
    {"rule": "FLAG-003", "clean": "谬误甚矣", "corrupt": "谬□甚矣"},
    {"rule": "FLAG-004", "clean": "易曰噬嗑", "corrupt": "易o噬嗑"},
    {"rule": "FLAG-005", "clean": "兹不复赘", "corrupt": "兹不复\ufffd"},
    {"rule": "FLAG-006", "clean": "四时行焉", "corrupt": "四时行\ue000"},
]


def _occ(text: str, needle: str) -> list:
    out, start = [], 0
    while True:
        i = text.find(needle, start)
        if i < 0:
            break
        out.append((i, i + len(needle)))
        start = i + 1
    return out


def _anchored_xu(text: str) -> list:
    """SYS-009 注入点：邻天干地支或「三」的「戌」单字。"""
    out = []
    anchors = STEMS + BRANCHES + "三"
    for i, ch in enumerate(text):
        if ch != "戌":
            continue
        prev = text[i - 1] if i > 0 else ""
        nxt = text[i + 1] if i + 1 < len(text) else ""
        if prev in anchors or nxt in BRANCHES:
            out.append((i, i + 1))
    return out


def base_injections(base: str, profile: str) -> list:
    """在单份底本上生成注入（互不重叠），返回 [{offset,length,rule,action,clean,corrupt}]。"""
    claimed = [False] * len(base)
    inj = []

    def claim(span) -> bool:
        if span[0] >= span[1]:
            return False
        if any(claimed[i] for i in range(span[0], span[1])):
            return False
        for i in range(span[0], span[1]):
            claimed[i] = True
        return True

    def diff_span(span, corrupt):
        """把 clean→corrupt 的差异收窄到真正被改动的字符区间（同长度替换）。"""
        s, e = span
        clean = base[s:e]
        if len(clean) != len(corrupt):
            raise ValueError("注入必须同长度: %r -> %r" % (clean, corrupt))
        p = 0
        while p < len(clean) and clean[p] == corrupt[p]:
            p += 1
        q = 0
        while q < len(clean) - p and clean[len(clean) - 1 - q] == corrupt[len(corrupt) - 1 - q]:
            q += 1
        return (s + p, e - q), clean[p:len(clean) - q], corrupt[p:len(corrupt) - q]

    def add(rule, action, span, corrupt):
        dspan, clean_seg, corrupt_seg = diff_span(span, corrupt)
        add_span = dspan
        if not claim(add_span):
            return False
        inj.append({
            "offset": add_span[0], "length": add_span[1] - add_span[0],
            "rule": rule, "action": action,
            "clean": clean_seg, "corrupt": corrupt_seg,
        })
        return True

    # 先放多字短语，避免被单字规则抢占
    for spec in SIMPLE_SPECS:
        for span in _occ(base, spec["clean"]):
            add(spec["rule"], _action_of(spec["rule"]), span, spec["corrupt"])

    # 己巳：偶数次注入「己已」(SYS-007)，奇数次注入「已巳」(SYS-008)
    for idx, span in enumerate(_occ(base, "己巳")):
        rule = "SYS-007" if idx % 2 == 0 else "SYS-008"
        add(rule, "fix", span, "己已" if rule == "SYS-007" else "已巳")

    # 戌 → 戍（仅锚定位置，SYS-009）
    for span in _anchored_xu(base):
        add("SYS-009", "fix", span, "戍")

    # 异体归正（仅 siku profile）
    if profile == "siku":
        for clean, corrupt in VAR_PAIRS:
            for span in _occ(base, clean):
                add("VAR-001", "fix", span, corrupt)

    inj.sort(key=lambda x: x["offset"])
    return inj


def _action_of(rule: str) -> str:
    if rule.startswith("SYS") or rule.startswith("VAR"):
        return "fix"
    if rule.startswith("REV"):
        return "review"
    return "flag"


def build_document(base: str, profile: str, min_injections: int) -> tuple:
    per = base_injections(base, profile)
    copies = max(1, int(math.ceil(min_injections / max(1, len(per)))))
    parts, truth = [], []
    for c in range(copies):
        buf = list(base)
        off = c * len(base)
        for x in per:
            buf[x["offset"]: x["offset"] + x["length"]] = list(x["corrupt"])
            t = dict(x)
            t["offset"] = x["offset"] + off
            truth.append(t)
        parts.append("".join(buf))
    return "".join(parts), truth, copies, per


def evaluate(base: str, rules: dict, profile: str, min_injections: int) -> dict:
    doc, truth, copies, per = build_document(base, profile, min_injections)
    hits = eng.scan(doc, rules, profile=profile)
    clean_hits = eng.scan(base, rules, profile=profile)
    fixed, changes = eng.fix(doc, rules, profile=profile)

    # 命中与注入点按「同规则 + 字符区间相交」对齐（命中可能只覆盖改动的单字）
    def find_truth_idx(h):
        hs, he = h["offset"], h["offset"] + len(h["text"])
        for idx, t in enumerate(truth):
            if t["rule"] != h["rule"]:
                continue
            ts, te = t["offset"], t["offset"] + t["length"]
            if hs < te and ts < he:
                return idx
        return None

    matched_ids = set()
    extra = []
    for h in hits:
        idx = find_truth_idx(h)
        if idx is None:
            extra.append(h)
        else:
            matched_ids.add(idx)
    matched = [t for i, t in enumerate(truth) if i in matched_ids]
    missed = [t for i, t in enumerate(truth) if i not in matched_ids]

    tp = len(matched)
    fn = len(missed)
    fp = len(extra)
    precision = tp / (tp + fp) if (tp + fp) else 0.0
    recall = tp / (tp + fn) if (tp + fn) else 0.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0

    # 期望 fix 输出：仅把 fix 注入还原为原字，review/flag 注入保持原样
    exp = list(doc)
    for t in truth:
        if t["action"] == "fix":
            exp[t["offset"]: t["offset"] + t["length"]] = list(t["clean"])
    expected_output = "".join(exp)
    exact = fixed == expected_output

    fix_truth = [t for t in truth if t["action"] == "fix"]
    fix_ok = 0
    for t in fix_truth:
        seg = fixed[t["offset"]: t["offset"] + t["length"]]
        if seg == t["clean"]:
            fix_ok += 1
    nonfix_truth = [t for t in truth if t["action"] != "fix"]
    nonfix_kept = sum(
        1 for t in nonfix_truth
        if fixed[t["offset"]: t["offset"] + t["length"]] == t["corrupt"]
    )

    per_rule = {}
    for t in truth:
        r = per_rule.setdefault(t["rule"], {"injected": 0, "detected": 0, "corrected": 0, "fp": 0})
        r["injected"] += 1
    for t in matched:
        per_rule[t["rule"]]["detected"] += 1
    for t in fix_truth:
        if fixed[t["offset"]: t["offset"] + t["length"]] == t["clean"]:
            per_rule[t["rule"]]["corrected"] += 1
    for h in extra:
        r = per_rule.setdefault(h["rule"], {"injected": 0, "detected": 0, "corrected": 0, "fp": 0})
        r["fp"] += 1

    def sample(items, n=5):
        return [{"offset": x["offset"], "rule": x["rule"], "text": x.get("corrupt") or x.get("text")}
                for x in items[:n]]

    return {
        "profile": profile,
        "copies": copies,
        "injected_per_copy": len(per),
        "chars": len(doc),
        "clean_control_hits": len(clean_hits),
        "injected": len(truth),
        "tp": tp, "fn": fn, "fp": fp,
        "precision": round(precision, 6),
        "recall": round(recall, 6),
        "f1": round(f1, 6),
        "fix_injected": len(fix_truth),
        "fix_corrected": fix_ok,
        "fix_full_text_exact": exact,
        "review_flag_injected": len(nonfix_truth),
        "review_flag_untouched": nonfix_kept,
        "by_rule": dict(sorted(per_rule.items())),
        "missed_samples": sample(missed),
        "fp_samples": sample(extra),
    }


def render_html(payload: dict) -> str:
    from string import Template

    rows = []
    for prof, res in payload["profiles"].items():
        for rid, r in res["by_rule"].items():
            det = r["detected"] / r["injected"] * 100 if r["injected"] else 0.0
            cor = r["corrected"] / r["injected"] * 100 if r["injected"] else 0.0
            rows.append(
                "<tr><td><code>%s</code></td><td>%s</td><td class=n>%d</td><td class=n>%d</td>"
                "<td class=n>%d</td><td class=n>%d</td><td class=n>%.1f%%</td>"
                "<td class=n>%d</td><td class=n>%.1f%%</td></tr>"
                % (html.escape(prof), html.escape(rid), r["injected"], r["detected"],
                   r["corrected"], r["fp"], det, r["corrected"],
                   cor if r["injected"] else 0.0)
            )
    cards = []
    for prof, res in payload["profiles"].items():
        cards.append(
            "<div class=card><h3>%s <span class=sub>%s</span></h3>"
            "<div class=kpi><div><b>%.2f%%</b><span>Precision</span></div>"
            "<div><b>%.2f%%</b><span>Recall</span></div>"
            "<div><b>%.2f%%</b><span>F1</span></div></div>"
            "<p>注入 <b>%d</b> 处（%d 份底本 × 每份 %d 处）· 检出 <b>%d</b> · 漏检 <b>%d</b> · 误报 <b>%d</b></p>"
            "<p>fix 还原 <b>%d / %d</b> · 全文逐字节还原 <b>%s</b> · review/flag 保持原样 <b>%d / %d</b> · 干净对照命中 <b>%d</b></p>"
            "</div>" % (
                html.escape(prof), html.escape(payload["profiles_labels"].get(prof, "")),
                res["precision"] * 100, res["recall"] * 100, res["f1"] * 100,
                res["injected"], res["copies"], res["injected_per_copy"],
                res["tp"], res["fn"], res["fp"],
                res["fix_corrected"], res["fix_injected"],
                "是" if res["fix_full_text_exact"] else "否",
                res["review_flag_untouched"], res["review_flag_injected"],
                res["clean_control_hits"],
            )
        )

    tpl = Template("""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>classics-ocr-proofread · 注入式评测报告</title>
<style>
:root{--bg:#f6f7f9;--card:#fff;--fg:#1f2328;--muted:#57606a;--line:#d0d7de;--ok:#1a7f37;--accent:#0969da}
*{box-sizing:border-box}
body{margin:0;font-family:-apple-system,"Segoe UI","Microsoft YaHei",sans-serif;background:var(--bg);color:var(--fg);line-height:1.65}
.wrap{max-width:1040px;margin:0 auto;padding:36px 20px 60px}
h1{font-size:26px;margin:0 0 6px}
h2{font-size:19px;margin:34px 0 12px;border-left:4px solid var(--accent);padding-left:10px}
h3{margin:0 0 8px;font-size:16px}
.sub{font-weight:400;color:var(--muted);font-size:13px}
.lead{color:var(--muted);margin:0 0 20px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:18px 20px;margin:14px 0}
.kpi{display:flex;gap:28px;margin:10px 0 8px;flex-wrap:wrap}
.kpi div{display:flex;flex-direction:column}
.kpi b{font-size:24px;color:var(--ok)}
.kpi span{font-size:12px;color:var(--muted)}
.card p{margin:4px 0;font-size:14px}
table{width:100%;border-collapse:collapse;background:var(--card);border:1px solid var(--line);border-radius:8px;overflow:hidden;font-size:13px}
th,td{padding:7px 9px;border-bottom:1px solid var(--line);text-align:left}
th{background:#eef1f4;font-weight:600}
td.n{text-align:right;font-variant-numeric:tabular-nums}
tr:last-child td{border-bottom:none}
code{background:#eef1f4;padding:1px 5px;border-radius:4px;font-size:12px}
.note{font-size:13px;color:var(--muted)}
ul{margin:6px 0 0 20px;padding:0}
li{margin:3px 0;font-size:14px}
footer{margin-top:36px;font-size:12px;color:var(--muted)}
</style>
</head>
<body><div class=wrap>
<h1>古籍 OCR 讹字后校 · 注入式评测报告</h1>
<p class=lead>变量：同一份干净底本人工注入可控讹字（同长度替换），逐偏移对齐 ground truth。规则版本 $version，生成于 $date。</p>
$cards
<h2>方法</h2>
<ul>
<li><b>底本</b>：<code>tests/fixtures/bench_base.txt</code>，${base_chars} 字干净文本，default / siku 两个 profile 下均 0 命中；含合法例外（日禄归时、谪戍、乂用三德、则日月、赢余）。</li>
<li><b>注入</b>：按规则表逐条构造可控讹字（如 戊己→戊巳、甲己→甲巳、锚定戌→戍、诗曰→诗日、异体归正 26 字表），同长度替换保证偏移不漂移；每 profile 自动复制底本至注入数 ≥ ${min_inj} 处。</li>
<li><b>指标</b>：TP = 注入点被同规则命中，FN = 漏检，FP = 命中不落在任何注入点；fix 类的「还原」指 fix 后该偏移恢复为原字；「全文逐字节还原」指 fix 输出与期望输出（仅还原 fix 注入、保留 review/flag 注入）完全一致。</li>
<li><b>对照</b>：未注入底本在对应 profile 下扫描，命中数须为 0；review/flag 注入点 fix 后必须保持原样。</li>
</ul>
<h2>按规则明细</h2>
<table>
<thead><tr><th>profile</th><th>规则</th><th class=n>注入</th><th class=n>检出</th><th class=n>还原</th><th class=n>FP</th><th class=n>检出率</th><th class=n>还原数</th><th class=n>还原率</th></tr></thead>
<tbody>
$rows
</tbody>
</table>
<p class=note>注：review/flag 规则的「还原」列为 0 属正常——它们只标不改；表中检出率即其召回率。</p>
<h2>复现</h2>
<p class=note><code>python bench_ocr_proofread.py --min-injections ${min_inj} --out bench_result.json --html docs/benchmark.html</code></p>
<footer>classics-ocr-proofread v$version · 规则表 assets/rules.json（$rule_count 条）· MIT License</footer>
</div></body></html>
""")
    return tpl.safe_substitute(
        version=html.escape(str(payload["rules_version"])),
        date=html.escape(str(payload["date"])),
        cards="\n".join(cards),
        rows="\n".join(rows),
        base_chars=payload["base_chars"],
        min_inj=payload["min_injections"],
        rule_count=payload["rule_count"],
    )


def main(argv=None) -> int:
    eng._utf8_stdio()
    ap = argparse.ArgumentParser(description="注入式评测：precision / recall / F1")
    ap.add_argument("--min-injections", type=int, default=1000)
    ap.add_argument("--out", default=str(ROOT / "bench_result.json"))
    ap.add_argument("--html", default=str(ROOT / "docs" / "benchmark.html"))
    ap.add_argument("--no-html", action="store_true")
    args = ap.parse_args(argv)

    rules = eng.load_rules()
    base = eng.read_text(BASE)
    profiles_out, labels = {}, {}
    for prof in eng.list_profiles(rules):
        labels[prof] = eng.list_profiles(rules)[prof].get("label", "")
        profiles_out[prof] = evaluate(base, rules, prof, args.min_injections)

    from datetime import date

    payload = {
        "schema": "classics-ocr-proofread-bench/1",
        "date": date.today().isoformat(),
        "rules_version": rules.get("version"),
        "rule_count": len(rules.get("rules", [])),
        "base": str(BASE.relative_to(ROOT)).replace("\\", "/"),
        "base_chars": len(base),
        "min_injections": args.min_injections,
        "profiles_labels": labels,
        "profiles": profiles_out,
    }
    eng.write_text(args.out, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    if not args.no_html:
        eng.write_text(args.html, render_html(payload))

    for prof, res in profiles_out.items():
        print("[%s] 注入 %d = TP %d + FN %d, FP %d | P=%.4f R=%.4f F1=%.4f | fix %d/%d, 全文还原=%s, 对照命中=%d"
              % (prof, res["injected"], res["tp"], res["fn"], res["fp"],
                 res["precision"], res["recall"], res["f1"],
                 res["fix_corrected"], res["fix_injected"],
                 res["fix_full_text_exact"], res["clean_control_hits"]))
    print("json ->", args.out)
    if not args.no_html:
        print("html ->", args.html)
    # 任一 profile 有漏检/误报/未还原即非零退出，供 CI 当门禁
    bad = any(
        r["fn"] or r["fp"] or not r["fix_full_text_exact"] or r["clean_control_hits"]
        for r in profiles_out.values()
    )
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
