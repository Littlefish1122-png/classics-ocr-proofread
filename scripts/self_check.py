#!/usr/bin/env python3
"""规则层自检：规则表结构、每条规则例子、profile、卷首说明区、正/负语料、fix 结果、保护字。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import rule_engine as eng  # noqa: E402

FIX = ROOT / "tests" / "fixtures"
PASS = 0
FAIL = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print("PASS  %s%s" % (name, ("  " + detail) if detail else ""))
    else:
        FAIL += 1
        print("FAIL  %s%s" % (name, ("  " + detail) if detail else ""))


def main() -> int:
    eng._utf8_stdio()
    rules = eng.load_rules()

    problems = eng.validate_rules(rules)
    check("规则表结构校验", not problems, "; ".join(problems))

    passed, failed = eng.check_examples(rules)
    check("每条规则的 hit/miss 例子", not failed,
          "%d/%d 通过" % (passed, len(rules["rules"])))
    for rid, kind, s in failed:
        print("      %s %s: %r" % (rid, kind, s))

    # ---- profile：按底本启用规则 ----
    profs = eng.list_profiles(rules)
    check("profiles 定义存在", "default" in profs and "siku" in profs,
          ", ".join("%s=%s" % (k, v.get("label", "")) for k, v in profs.items()))
    n_default = len(eng.select_rules(rules, "default")["rules"])
    n_siku = len(eng.select_rules(rules, "siku")["rules"])
    check("default 不含 VAR-001 / siku 含 VAR-001",
          n_default == len(rules["rules"]) - 1 and n_siku == len(rules["rules"]),
          "default %d 条 / siku %d 条 / 全部 %d 条" % (n_default, n_siku, len(rules["rules"])))

    var_line = "㸔㑹夀寳歩靑"
    check("default 不启用异体归正", eng.scan(var_line, rules, profile="default") == []
          and eng.fix(var_line, rules, profile="default") == (var_line, []))
    siku_fixed_var, siku_var_changes = eng.fix(var_line, rules, profile="siku")
    check("siku 启用异体归正", siku_fixed_var == "看会寿宝步青"
          and len(siku_var_changes) == 6,
          siku_fixed_var)

    # 未知 profile 必须显式报错
    try:
        eng.select_rules(rules, "no-such-profile")
        bad_profile_ok = False
    except ValueError:
        bad_profile_ok = True
    check("未知 profile 报错", bad_profile_ok)

    # 引用未定义 profile 的规则表应被校验抓出
    broken = json.loads(json.dumps(rules, ensure_ascii=False))
    broken["rules"][0]["profiles"] = ["ghost"]
    check("非法 profile 引用被校验抓出",
          any("未知 profile" in p for p in eng.validate_rules(broken)))

    # ---- 正/负语料 ----
    pos = eng.read_text(FIX / "sample_positive.txt")
    neg = eng.read_text(FIX / "sample_negative.txt")

    pos_hits_def = eng.scan(pos, rules, profile="default")
    pos_hits_siku = eng.scan(pos, rules, profile="siku")
    neg_hits_def = eng.scan(neg, rules, profile="default")
    neg_hits_siku = eng.scan(neg, rules, profile="siku")

    pos_ids_def = {h["rule"] for h in pos_hits_def}
    pos_ids_siku = {h["rule"] for h in pos_hits_siku}

    # 特殊字符规则用内联样本覆盖（避免源码/文件里难以直视的控制字符）
    special = {"FLAG-005": "\ufffd", "FLAG-006": "\ue000"}
    for rid, ch in special.items():
        if any(h["rule"] == rid for h in eng.scan("字" + ch + "符", rules)):
            pos_ids_def.add(rid)
            pos_ids_siku.add(rid)

    all_ids = {r["id"] for r in rules["rules"]}
    default_ids = {r["id"] for r in eng.select_rules(rules, "default")["rules"]}
    missing_def = sorted(default_ids - pos_ids_def)
    missing_siku = sorted(all_ids - pos_ids_siku)
    check("正例覆盖 default 全部规则", not missing_def,
          "缺: %s" % missing_def if missing_def else "共 %d 条" % len(default_ids))
    check("正例覆盖 siku 全部规则", not missing_siku,
          "缺: %s" % missing_siku if missing_siku else "共 %d 条" % len(all_ids))

    check("负例零误报（default）", len(neg_hits_def) == 0,
          "" if not neg_hits_def else str([(h["rule"], h["text"]) for h in neg_hits_def]))
    check("负例零误报（siku）", len(neg_hits_siku) == 0,
          "" if not neg_hits_siku else str([(h["rule"], h["text"]) for h in neg_hits_siku]))

    # fix 在负例上必须逐字节不变（两个 profile）
    neg_fixed_def, _ = eng.fix(neg, rules, profile="default")
    neg_fixed_siku, _ = eng.fix(neg, rules, profile="siku")
    check("负例 fix 后逐字节不变", neg_fixed_def == neg and neg_fixed_siku == neg)

    fixed_def, changes_def = eng.fix(pos, rules, profile="default")
    fixed_siku, changes_siku = eng.fix(pos, rules, profile="siku")
    must = [
        "又云四柱", "又曰五行", "〔又〕又云", "助我者众", "缵绪有承",
        "戊己属土", "戊己为财", "甲己之年丙作首", "甲己合而化土",
        "甲午、己巳、丙寅", "己巳林木",
        "寅午戌，辰戌丑未，酉戌亥，三戌，戊戌，壬戌",
        "诗曰：云云；断曰：云云",
    ]
    absent = [s for s in must if s not in fixed_def]
    check("正例 fix 结果符合预期（default）", not absent,
          "缺: %s" % absent if absent else "%d 处改动" % len(changes_def))
    check("正例 fix 结果符合预期（siku）",
          all(s in fixed_siku for s in must) and "看会寿宝步青" in fixed_siku
          and len(changes_siku) == len(changes_def) + 6,
          "%d 处改动" % len(changes_siku))

    # review / flag 不得被 fix 改动
    keep = ["南方己午火", "七岁前赢疾", "卯与戍合，九月建戍",
            "玄??", "以人事?之", "谬□甚矣", "易o噬嗑"]
    broken_keep = [s for s in keep if s not in fixed_def or s not in fixed_siku]
    check("review/flag 只标不改", not broken_keep,
          "被改动: %s" % broken_keep if broken_keep else "")

    # 保护字：任何规则不得改动
    guard = "乾坤 乾隆 乾造 王昺 沈㴶 焦竑 林廷㭿 橐籥 亶 尪"
    guard_fixed_def, guard_changes_def = eng.fix(guard, rules, profile="default")
    guard_fixed_siku, guard_changes_siku = eng.fix(guard, rules, profile="siku")
    check("保护字零改动", guard_fixed_def == guard and guard_fixed_siku == guard
          and not guard_changes_def and not guard_changes_siku)

    # 日禄归时 / 合法本义 / 合法「乂」在 fix 后原样保留；扫描也无命中
    legit_lines = [
        "日禄归时：甲寅、丁午、戊巳、己午、庚申、壬亥、癸子。",
        "将军镇戍边，谪戍十五年，戍卒守关。",
        "五行大义：乂用三德，从作乂，乂时旸若。",
        "盖日月照临之宫；是故日月不过；则日月星辰不能变。",
        "甲己合土，己巳年，戊戌年。",
        "南方丙丁巳午火局，甲乙寅卯属木，庚辛申酉属金，辰戌丑未属土。",
    ]
    for s in legit_lines:
        hits_s = eng.scan(s, rules)
        hits_siku_s = eng.scan(s, rules, profile="siku")
        check("合法用法保留: " + s[:18],
              s in neg_fixed_def and s in neg_fixed_siku and not hits_s and not hits_siku_s,
              "" if not (hits_s or hits_siku_s) else str(
                  [(h["rule"], h["text"]) for h in hits_s + hits_siku_s]))

    # ---- 卷首说明区（【撰者】…至 ---- 分隔行）默认整区跳过 ----
    header = (
        "三命通会（测试本）\n"
        "\n"
        "【撰者】明 万民英\n"
        "【字形】异体字（㸔、㑹、夀、寳、歩 等）另按表归正。\n"
        "【体例】〔　〕内为双行小字注；◇ 为篇题。\n"
        "【示例】讹字如「戊巳属土」「甲巳之年」「乂云」。\n"
        "--------------------------------------------\n"
        "\n"
    )
    body = "◇原造化之始\n\n戊巳属土，甲巳之年丙作首；乂云四柱；㸔命。\n"
    doc = header + body
    fm_end = eng.front_matter_end(doc, rules)
    sep_line_end = header.index("\n", header.index("----")) + 1
    check("卷首说明区边界定位", fm_end == sep_line_end,
          "fm_end=%d, 期望=%d" % (fm_end, sep_line_end))

    fm_hits_def = eng.scan(doc, rules, profile="default")
    fm_hits_siku = eng.scan(doc, rules, profile="siku")
    header_only_chars = ("㑹", "夀", "寳", "歩")
    check("卷首说明区默认不扫描（含 siku 的异体例子）",
          all(h["offset"] >= fm_end for h in fm_hits_def + fm_hits_siku)
          and not any(h["text"] in header_only_chars for h in fm_hits_siku)
          and len(fm_hits_siku) == 4,
          "body 命中 %d 处（正文应 4 处）" % len(fm_hits_siku))

    fm_fixed, fm_changes = eng.fix(doc, rules, profile="siku")
    check("fix 跳过卷首说明区、正文照改",
          fm_fixed.startswith(header) and fm_fixed.endswith("戊己属土，甲己之年丙作首；又云四柱；看命。\n")
          and all(c["offset"] >= fm_end for c in fm_changes),
          "%d 处改动，全部在说明区之后" % len(fm_changes))

    incl_hits = eng.scan(doc, rules, profile="siku", include_front_matter=True)
    check("--include-front-matter 可恢复扫描说明区",
          any(h["offset"] < fm_end for h in incl_hits),
          "说明区内命中 %d 处" % sum(1 for h in incl_hits if h["offset"] < fm_end))

    # 没有【 元数据的普通文档不应被误判为说明区
    plain = "卷一\n\n----\n\n戊巳属土\n"
    check("无【元数据的文档不做说明区跳过", eng.front_matter_end(plain, rules) == 0)
    # 说明区过长的文档不按说明区处理
    long_head = "【撰者】某\n" + ("正文行\n" * 100) + "----\n"
    check("超长前言不做说明区跳过",
          eng.front_matter_end(long_head + "戊巳属土\n", rules) == 0)

    # ---- 报告结构 ----
    payload = {"schema": "classics-ocr-proofread/1",
               "summary": eng.summarize(pos_hits_siku),
               "results": [{"file": "sample_positive.txt", "chars": len(pos),
                            "summary": eng.summarize(pos_hits_siku), "hits": pos_hits_siku}]}
    blob = json.dumps(payload, ensure_ascii=False)
    check("报告 JSON 可序列化且含 schema", '"schema": "classics-ocr-proofread/1"' in blob)
    check("命中带行列号", all(isinstance(h["line"], int) and h["line"] >= 1
                             for h in pos_hits_siku))

    first_line_hits = [h for h in eng.scan("戊巳属土\n甲巳之年", rules) if h["action"] == "fix"]
    check("行号定位正确", first_line_hits and first_line_hits[0]["line"] == 1
          and any(h["line"] == 2 for h in first_line_hits))

    # 幂等：对 fix 结果再跑一次 fix，不应再有 fix 命中
    fixed2, changes2 = eng.fix(fixed_siku, rules, profile="siku")
    check("fix 幂等（二次运行零改动）", fixed2 == fixed_siku and not changes2,
          "" if not changes2 else str([(h["rule"], h["text"]) for h in changes2]))

    print("\n%d passed, %d failed" % (PASS, FAIL))
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
