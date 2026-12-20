#!/usr/bin/env python3
"""古籍 OCR 讹字后校——规则引擎 v0.1.0。

只做三件事：装规则（含 profile 与卷首说明区跳过）、扫描、按 fix 规则改写。
规则全部在 assets/rules.json，本文件不含任何具体讹字知识。

用法：
    python rule_engine.py profiles
    python rule_engine.py check-rules
    python rule_engine.py scan <file> [<file> ...] [--profile siku] [--report out.json]
    python rule_engine.py fix <input> -o <output> [--profile siku] [--report out.json]

三种动作：
    fix   确定性替换，可自动改
    review 待核候选，只标出并给候选字
    flag  缺字/污损/残留，只标注不猜测

profile（按底本启用规则）：
    default  通用底本：全部通用规则，不含仅限特定底本的 VAR-001（异体归正）
    siku     四库本：额外启用 VAR-001 异体归正（26 字表）
卷首说明区（【撰者】【底本】【字形】【体例】…至首个 ---- 分隔行）默认整区跳过，
scan/fix 均可加 --include-front-matter 关闭跳过。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RULES_PATH = ROOT / "assets" / "rules.json"
ACTION_ORDER = ("fix", "review", "flag")
CATEGORIES = ("异体归正", "系统讹写", "形近混淆", "缺字污损", "编码残留")


def _utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass


def read_text(path) -> str:
    with open(path, "r", encoding="utf-8", newline="") as f:
        return f.read()


def write_text(path, text: str) -> None:
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)


def load_rules(path=None) -> dict:
    return json.loads(read_text(path or RULES_PATH))


def list_profiles(rules: dict) -> dict:
    """返回 profile 定义表（至少含 default）。"""
    profs = rules.get("profiles")
    if not profs:
        return {"default": {"label": "默认", "description": ""}}
    return profs


def select_rules(rules: dict, profile: str = "default") -> dict:
    """按 profile 过滤规则，返回浅拷贝（不改原 rules）。

    规则若带 ``profiles: [...]``，只在所列 profile 中启用；不带则所有 profile 启用。
    """
    profs = list_profiles(rules)
    if profile not in profs:
        raise ValueError("未知 profile %r（可选：%s）" % (profile, ", ".join(profs)))
    keep = [
        r for r in rules.get("rules", [])
        if not r.get("profiles") or profile in r["profiles"]
    ]
    out = dict(rules)
    out["rules"] = keep
    out["_profile"] = profile
    return out


def _compile(rules: dict) -> list:
    """返回按 order 排序并已编译正则的规则副本。"""
    out = []
    for raw in rules.get("rules", []):
        r = dict(raw)
        if r["type"] == "regex":
            r["_re"] = re.compile(r["pattern"])
        elif r["type"] == "map":
            r["_map"] = dict(r["map"])
        else:
            raise ValueError("未知规则类型 %r (%s)" % (r["type"], r["id"]))
        out.append(r)
    out.sort(key=lambda r: (r.get("order", 999), r["id"]))
    return out


def validate_rules(rules: dict) -> list:
    """结构校验，返回问题列表（空 = 通过）。"""
    problems = []
    if rules.get("schema") != "classics-ocr-rules/1":
        problems.append("schema 不是 classics-ocr-rules/1")
    profs = list_profiles(rules)
    fm = rules.get("front_matter")
    if fm is not None:
        if not isinstance(fm, dict):
            problems.append("front_matter 必须是对象")
        else:
            try:
                re.compile(fm.get("separator", ""))
            except re.error as exc:
                problems.append("front_matter.separator 非法: %s" % exc)
    seen = set()
    for r in rules.get("rules", []):
        rid = r.get("id", "<no id>")
        if rid in seen:
            problems.append("重复 id: " + rid)
        seen.add(rid)
        if r.get("action") not in ACTION_ORDER:
            problems.append(rid + ": action 非法")
        if r.get("category") not in CATEGORIES:
            problems.append(rid + ": category 非法")
        prof_list = r.get("profiles")
        if prof_list is not None:
            if not isinstance(prof_list, list) or not prof_list:
                problems.append(rid + ": profiles 必须是非空数组")
            else:
                for p in prof_list:
                    if p not in profs:
                        problems.append("%s: 未知 profile %r" % (rid, p))
        if r.get("type") not in ("regex", "map"):
            problems.append(rid + ": type 非法")
            continue
        if r["type"] == "regex":
            try:
                re.compile(r["pattern"])
            except re.error as exc:
                problems.append("%s: 正则编译失败 %s" % (rid, exc))
            if r["action"] == "fix" and "replacement" not in r:
                problems.append(rid + ": fix 规则缺 replacement")
        else:
            if r["action"] != "fix":
                problems.append(rid + ": map 规则只能是 fix")
            for k, v in r.get("map", {}).items():
                if len(k) != 1 or len(v) != 1:
                    problems.append("%s: map 只允许单字映射" % rid)
        skip = r.get("skip", {})
        if "if_next" in skip:
            try:
                re.compile(skip["if_next"])
            except re.error as exc:
                problems.append("%s: skip.if_next 非法 %s" % (rid, exc))
        ctx = skip.get("if_context")
        if ctx:
            try:
                re.compile(ctx["pattern"])
            except re.error as exc:
                problems.append("%s: skip.if_context 非法 %s" % (rid, exc))
    prot = rules.get("protect", {}).get("chars", [])
    for c in prot:
        if len(c) != 1:
            problems.append("protect.chars 只允许单字: %r" % c)
    return problems


def front_matter_end(text: str, rules: dict) -> int:
    """返回卷首说明区结束偏移（=分隔行含换行之后）；无说明区返回 0。

    判定：文件开头到首个由 8 个以上 ``-``/``─``/``—`` 组成的分隔行之间为元数据区，
    该区须含 ``must_contain``（默认「【」）且不超过 ``max_lines`` 行。
    """
    fm = rules.get("front_matter") or {}
    if not fm.get("enabled", False):
        return 0
    pat = fm.get("separator")
    if not pat:
        return 0
    m = re.search(pat, text)
    if not m:
        return 0
    head = text[: m.start()]
    must = fm.get("must_contain")
    if must and must not in head:
        return 0
    max_lines = int(fm.get("max_lines", 80))
    if head.count("\n") + 1 > max_lines:
        return 0
    nl = text.find("\n", m.end())
    return len(text) if nl == -1 else nl + 1


def _protected_positions(text: str, rules: dict) -> set:
    chars = set(rules.get("protect", {}).get("chars", []))
    return {i for i, ch in enumerate(text) if ch in chars}


def _is_skipped(rule: dict, text: str, start: int, end: int) -> bool:
    skip = rule.get("skip") or {}
    nxt = skip.get("if_next")
    if nxt and re.match(nxt, text[end:]):
        return True
    ctx = skip.get("if_context")
    if ctx:
        w = int(ctx.get("window", 60))
        window = text[max(0, start - w): min(len(text), end + w)]
        if re.search(ctx["pattern"], window):
            return True
    return False


def _line_col(text: str, offset: int) -> tuple:
    line = text.count("\n", 0, offset) + 1
    last_nl = text.rfind("\n", 0, offset)
    col = offset - last_nl
    return line, col


def _make_hit(rule: dict, text: str, start: int, end: int, replacement=None) -> dict:
    line, col = _line_col(text, start)
    hit = {
        "rule": rule["id"],
        "category": rule["category"],
        "action": rule["action"],
        "line": line,
        "col": col,
        "offset": start,
        "text": text[start:end],
        "message": rule.get("message", ""),
    }
    if replacement is not None:
        hit["replacement"] = replacement
    elif rule["action"] == "review" and rule.get("suggestion"):
        hit["suggestion"] = rule["suggestion"]
    return hit


def scan(text: str, rules: dict = None, actions: tuple = None, profile: str = "default",
         include_front_matter: bool = False) -> list:
    """在原文上扫描，返回全部命中（按 offset 排序）。

    profile 控制启用哪些规则；front_matter 说明区默认跳过。
    """
    rules = rules or load_rules()
    rules = select_rules(rules, profile)
    compiled = _compile(rules)
    protected = _protected_positions(text, rules)
    fm_end = 0 if include_front_matter else front_matter_end(text, rules)
    hits = []
    for r in compiled:
        if actions and r["action"] not in actions:
            continue
        if r["type"] == "map":
            for i, ch in enumerate(text):
                if i < fm_end or i in protected or ch not in r["_map"]:
                    continue
                hits.append(_make_hit(r, text, i, i + 1, r["_map"][ch]))
        else:
            for m in r["_re"].finditer(text):
                if m.end() == m.start():
                    continue
                if m.start() < fm_end:
                    continue
                if r["action"] == "fix" and any(p in protected for p in range(m.start(), m.end())):
                    continue
                if _is_skipped(r, text, m.start(), m.end()):
                    continue
                repl = None
                if r["action"] == "fix":
                    repl = m.expand(r["replacement"])
                hits.append(_make_hit(r, text, m.start(), m.end(), repl))
    hits.sort(key=lambda h: (h["offset"], h["rule"]))
    return hits


def fix(text: str, rules: dict = None, profile: str = "default",
        include_front_matter: bool = False) -> tuple:
    """按 order 依次应用所有 fix 规则，返回 (新文本, 改动列表)。"""
    rules = rules or load_rules()
    rules = select_rules(rules, profile)
    compiled = _compile(rules)
    protected_chars = set(rules.get("protect", {}).get("chars", []))
    changes = []
    current = text
    for r in compiled:
        if r["action"] != "fix":
            continue
        fm_end = 0 if include_front_matter else front_matter_end(current, rules)
        out = []
        last = 0
        changed = False
        if r["type"] == "map":
            for i, ch in enumerate(current):
                if i < fm_end or ch not in r["_map"] or ch in protected_chars:
                    continue
                out.append(current[last:i])
                out.append(r["_map"][ch])
                last = i + 1
                changes.append(_make_hit(r, current, i, i + 1, r["_map"][ch]))
                changed = True
        else:
            for m in r["_re"].finditer(current):
                if m.end() == m.start():
                    continue
                if m.start() < fm_end:
                    continue
                if any(c in protected_chars for c in m.group(0)):
                    continue
                if _is_skipped(r, current, m.start(), m.end()):
                    continue
                out.append(current[last:m.start()])
                out.append(m.expand(r["replacement"]))
                last = m.end()
                changes.append(_make_hit(r, current, m.start(), m.end(), m.expand(r["replacement"])))
                changed = True
        if changed:
            out.append(current[last:])
            current = "".join(out)
    return current, changes


def summarize(hits: list) -> dict:
    by_rule = {}
    for h in hits:
        by_rule[h["rule"]] = by_rule.get(h["rule"], 0) + 1
    return {
        "total": len(hits),
        "fix": sum(1 for h in hits if h["action"] == "fix"),
        "review": sum(1 for h in hits if h["action"] == "review"),
        "flag": sum(1 for h in hits if h["action"] == "flag"),
        "by_rule": dict(sorted(by_rule.items())),
    }


def check_examples(rules: dict) -> tuple:
    """用每条规则自带的 hit/miss 例子做验证。

    规则带 ``profiles`` 时在其首个 profile 下验证；不带则在 default 下验证。
    """
    total = len(rules.get("rules", []))
    passed = 0
    failed = []
    for r in rules.get("rules", []):
        if r.get("profiles") and not any(p in list_profiles(rules) for p in r["profiles"]):
            continue
        prof = (r.get("profiles") or ["default"])[0]
        ex = r.get("examples") or {}
        ok = True
        for s in ex.get("hit", []):
            if not any(h["rule"] == r["id"] for h in scan(s, rules, profile=prof)):
                failed.append((r["id"], "hit 未命中", s))
                ok = False
        for s in ex.get("miss", []):
            if any(h["rule"] == r["id"] for h in scan(s, rules, profile=prof)):
                failed.append((r["id"], "miss 误命中", s))
                ok = False
        if ok:
            passed += 1
    return passed, failed


def _brief(hits: list, limit: int = 0) -> str:
    lines = []
    for h in hits[: limit or None]:
        arrow = ""
        if "replacement" in h:
            arrow = " -> " + h["replacement"]
        elif "suggestion" in h:
            arrow = " (候选: %s)" % h["suggestion"]
        lines.append("  L%-4d C%-4d [%-6s %-8s] %r%s  %s" % (
            h["line"], h["col"], h["rule"], h["action"], h["text"], arrow, h["message"]))
    return "\n".join(lines)


def main(argv=None) -> int:
    _utf8_stdio()
    ap = argparse.ArgumentParser(description="古籍 OCR 讹字后校（规则引擎 v0.1.0）")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("profiles", help="列出可用 profile")

    p_chk = sub.add_parser("check-rules", help="校验规则表结构，并跑每条规则的 hit/miss 例子")
    p_chk.add_argument("--profile", default=None,
                       help="仅校验指定 profile 下的启用规则（默认逐条按所属 profile 校验）")

    p_scan = sub.add_parser("scan", help="扫描文件，输出命中报告")
    p_scan.add_argument("files", nargs="+")
    p_scan.add_argument("--profile", default="default")
    p_scan.add_argument("--include-front-matter", action="store_true",
                        help="不跳过卷首说明区（默认跳过）")
    p_scan.add_argument("--report", help="输出 JSON 报告路径")
    p_scan.add_argument("--quiet", action="store_true")

    p_fix = sub.add_parser("fix", help="应用 fix 规则写出修订文本")
    p_fix.add_argument("input")
    p_fix.add_argument("-o", "--output", required=True)
    p_fix.add_argument("--profile", default="default")
    p_fix.add_argument("--include-front-matter", action="store_true",
                       help="不跳过卷首说明区（默认跳过）")
    p_fix.add_argument("--report")

    args = ap.parse_args(argv)
    rules = load_rules()

    if args.cmd == "profiles":
        for name, meta in list_profiles(rules).items():
            n = len(select_rules(rules, name)["rules"])
            print("%-8s %-6s %2d 条规则  %s" % (name, meta.get("label", ""), n,
                                             meta.get("description", "")))
        return 0

    if args.cmd == "check-rules":
        problems = validate_rules(rules)
        if problems:
            print("规则表结构校验失败：")
            for p in problems:
                print("  -", p)
            return 1
        total = len(rules["rules"])
        if args.profile:
            sub = select_rules(rules, args.profile)
            passed, failed = check_examples(sub)
            print("check-rules[%s]: %d/%d 条规则例子通过" % (args.profile, passed, len(sub["rules"])))
        else:
            passed, failed = check_examples(rules)
            for rid, kind, s in failed:
                print("  FAIL %s %s: %r" % (rid, kind, s))
            counts = " / ".join("%s %d 条" % (n, len(select_rules(rules, n)["rules"]))
                                for n in list_profiles(rules))
            print("check-rules: %d/%d 条规则例子通过（%s）" % (passed, total, counts))
        return 0 if not failed else 1

    if args.cmd == "scan":
        results = []
        agg = []
        for path in args.files:
            text = read_text(path)
            hits = scan(text, rules, profile=args.profile,
                        include_front_matter=args.include_front_matter)
            results.append({
                "file": str(path), "chars": len(text),
                "front_matter_chars": (0 if args.include_front_matter
                                       else front_matter_end(text, rules)),
                "summary": summarize(hits), "hits": hits,
            })
            if not args.quiet:
                s = results[-1]["summary"]
                print("%s  (%d 字)  fix=%d review=%d flag=%d" % (
                    path, len(text), s["fix"], s["review"], s["flag"]))
                print(_brief(hits))
            agg.extend(hits)
        payload = {"schema": "classics-ocr-proofread/1",
                   "rules_version": rules.get("version"),
                   "profile": args.profile,
                   "summary": dict(summarize(agg), files=len(results)),
                   "results": results}
        if args.report:
            write_text(args.report, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
            if not args.quiet:
                print("report ->", args.report)
        elif args.quiet:
            sys.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
        return 0

    if args.cmd == "fix":
        text = read_text(args.input)
        fixed, changes = fix(text, rules, profile=args.profile,
                             include_front_matter=args.include_front_matter)
        write_text(args.output, fixed)
        protected = set(rules.get("protect", {}).get("chars", []))
        # 保护字计数不变是硬约束
        for c in protected:
            if text.count(c) != fixed.count(c):
                print("ERROR: 保护字 %r 计数被改变" % c)
                return 2
        payload = {"schema": "classics-ocr-proofread/1",
                   "rules_version": rules.get("version"),
                   "profile": args.profile,
                   "source": args.input, "chars": len(text),
                   "front_matter_chars": (0 if args.include_front_matter
                                          else front_matter_end(text, rules)),
                   "summary": summarize(changes), "changes": changes}
        if args.report:
            write_text(args.report, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
        print("fixed %d 处 -> %s" % (len(changes), args.output))
        print(_brief(changes))
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
