#!/usr/bin/env python3
"""flow-check：按全局 dev-flow 标准检查项目的状态看板、缩写对照表、状态日志、单元记录和汇报。

只读、仅标准库。用法：
    flow-check [项目根目录] [--report 汇报.md] [--strict] [--today YYYY-MM-DD]
退出码：有 FAIL 为 1；--strict 时有 WARN 也为 1；否则 0。
这是检查工具，不是门禁：没接 hook/CI 时不会自动拦截任何操作。
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

DEFAULTS = {
    "board": ".dev-flow/README.md",
    "glossary": ".dev-flow/glossary.md",
    "status_log": ".dev-flow/status-log.md",
    "units_dir": ".dev-flow/units",
    "max_board_lines": 60,
    "board_stale_days": 14,
    "unit_soft_lines": 150,
    "unit_hard_lines": 250,
    "report_max_lines": 10,
    "ignore_tokens": [],
}
BOARD_SECTIONS = ["生产现状", "进行中", "下一步", "待你决定", "入口"]
UNIT_SECTIONS = ["任务书", "用户确认", "独立检查", "交付状态"]
REPORT_LABELS = ["结论", "需要你做什么", "状态"]
FORBIDDEN = ["最新优先", "覆盖下文", "优先于下文", "优先于上段", "以本段为准"]
LONG_WARN, LONG_FAIL = 200, 400
# 内部代号（启发式）：U8a / U8a-5K（数字后带小写）、DEC-4 / E-66 / REQ-1（连字符编号）、S2.2（点分编号）。
# 不识别无数字代号（B、C）和纯字母数字（F1、HTTP2）；常见技术名词在 COMMON_TERMS 中忽略。
TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9_/.-])([A-Z]{1,5}(?:\d+[a-z]+|-\d+[a-z]?|\d+\.\d+)(?:[-.][0-9A-Za-z]+)*)(?![A-Za-z0-9_])")
COMMON_TERMS = {"UTF-8", "UTF-16", "SHA-1", "SHA-256", "SHA-512", "ISO-8601", "TLS-1.2", "TLS-1.3",
                "HTTP-1.1", "HTTP-2", "IPV-4", "IPV-6", "X-509", "CVE"}
# 提交号/哈希：7–64 位十六进制，且同时含数字和 a–f 字母（排除日期、纯数字）
HEX_RE = re.compile(r"\b(?=[0-9a-f]*[a-f])(?=[0-9a-f]*\d)[0-9a-f]{7,64}\b")
LINK_TARGET_RE = re.compile(r"\]\([^)]*\)")
COMMENT_RE = re.compile(r"<!--.*?-->", re.S)
HISTORY_LINE_RE = re.compile(r"^\s*(?:[-*]\s*)?(?:\*\*)?20\d\d-\d\d-\d\d")
DATE_RE = re.compile(r"更新于\s*(\d{4}-\d{2}-\d{2})")


@dataclass
class Result:
    items: list[tuple[str, str, str]] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)

    def add(self, level: str, code: str, msg: str) -> None:
        self.items.append((level, code, msg))

    def count(self, level: str) -> int:
        return sum(1 for lv, _, _ in self.items if lv == level)


def load_config(root: Path) -> dict:
    cfg = dict(DEFAULTS)
    p = root / ".dev-flow" / "flow-check.json"
    if p.is_file():
        cfg.update(json.loads(p.read_text(encoding="utf-8")))
    return cfg


def content_lines(text: str) -> list[str]:
    out, in_comment = [], False
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("<!--"):
            in_comment = "-->" not in s
            continue
        if in_comment:
            in_comment = "-->" not in s
            continue
        if s:
            out.append(line)
    return out


def headings(text: str) -> set[str]:
    return {m.group(1).strip() for m in re.finditer(r"^#{2,3}\s+(.+?)\s*$", text, re.M)}


def check_board(root: Path, cfg: dict, res: Result, today: dt.date) -> str:
    p = root / cfg["board"]
    if not p.is_file():
        res.add("FAIL", "B1", f"缺少状态看板 {cfg['board']}（模板 templates/dev-flow/状态看板.md（相对本包根目录））")
        return ""
    text = p.read_text(encoding="utf-8")
    lines = content_lines(text)
    m = DATE_RE.search("\n".join(lines[:5]))
    if not m:
        res.add("FAIL", "B2", "看板前 5 行缺少“更新于 YYYY-MM-DD”")
    else:
        try:
            age = (today - dt.date.fromisoformat(m.group(1))).days
            if age > cfg["board_stale_days"]:
                res.add("WARN", "B7", f"看板 {age} 天未更新（>{cfg['board_stale_days']}）")
        except ValueError:
            res.add("FAIL", "B2", f"更新日期格式无效：{m.group(1)}")
    hs = headings(text)
    for sec in BOARD_SECTIONS:
        if not any(h.startswith(sec) for h in hs):
            res.add("FAIL", "B3", f"看板缺少栏目“## {sec}”")
    if len(lines) > cfg["max_board_lines"]:
        res.add("FAIL", "B4", f"看板有效行 {len(lines)} 行，超过一屏上限 {cfg['max_board_lines']}；历史移到状态日志")
    visible = LINK_TARGET_RE.sub("]", COMMENT_RE.sub("", text))
    history = 0
    for i, line in enumerate(visible.splitlines(), 1):
        n = len(line)
        if n > LONG_FAIL:
            res.add("FAIL", "B5", f"约第 {i} 行可见 {n} 字（已忽略注释和链接地址），长段落应拆成短条目或移到单元记录")
        elif n > LONG_WARN:
            res.add("WARN", "B5", f"约第 {i} 行可见 {n} 字，偏长")
        if not line.lstrip().startswith("|") and HISTORY_LINE_RE.match(line):
            history += 1
    if history >= 2:
        res.add("WARN", "B8", f"看板有 {history} 行以日期开头，疑似堆叠历史；历史应追加到状态日志（需人工判断）")
    for phrase in FORBIDDEN:
        if phrase in text:
            res.add("FAIL", "B6", f"看板出现禁止写法“{phrase}”：只写当前事实，历史追加到状态日志")
    return text


def glossary_terms(text: str) -> set[str]:
    terms = set()
    for line in text.splitlines():
        if line.startswith("|") and not re.match(r"^\|\s*-", line):
            first = line.strip("|").split("|")[0]
            for t in re.split(r"[\s/、，,]+", first):
                if t:
                    terms.add(t.strip("`*"))
    return terms


def token_covered(token: str, terms: set[str]) -> bool:
    if token in terms:
        return True
    parts = re.split(r"[-.]", token)
    for k in range(1, len(parts)):
        if "-".join(parts[:k]) in terms or ".".join(parts[:k]) in terms:
            return True
    # 字母前缀族，如 U8a 覆盖 U8a-5K，E 覆盖 E-66
    head = re.match(r"[A-Z]+", token)
    return bool(head and (head.group(0) in terms or head.group(0) + "-*" in terms or head.group(0) + "*" in terms))


def check_glossary(root: Path, cfg: dict, res: Result, board_text: str) -> None:
    p = root / cfg["glossary"]
    if not p.is_file():
        res.add("WARN", "G1", f"缺少缩写对照表 {cfg['glossary']}")
        return
    missing = uncovered_tokens(board_text, load_terms(root, cfg))
    if missing:
        res.add("WARN", "G2", "看板中以下代号未登记在缩写对照表：" + "、".join(missing[:20]))


def load_terms(root: Path, cfg: dict) -> set[str]:
    p = root / cfg["glossary"]
    terms = glossary_terms(p.read_text(encoding="utf-8")) if p.is_file() else set()
    return terms | set(cfg["ignore_tokens"]) | COMMON_TERMS


def uncovered_tokens(text: str, terms: set[str]) -> list[str]:
    return sorted({t for t in TOKEN_RE.findall(text) if t.upper() not in COMMON_TERMS and not token_covered(t, terms)})


def check_status_log(root: Path, cfg: dict, res: Result) -> None:
    rel = cfg["status_log"]
    p = root / rel
    if not p.is_file():
        res.add("WARN", "L1", f"缺少状态日志 {rel}")
        return
    # 只追加 = 已提交版本必须是当前内容的前缀；只比较工作区与 HEAD，已提交的历史篡改不在范围内
    try:
        base = subprocess.run(["git", "-C", str(root), "show", f"HEAD:{rel}"], capture_output=True, text=True)
    except FileNotFoundError:
        res.add("WARN", "L3", "未找到 git，未核对状态日志是否只追加")
        return
    if base.returncode != 0:
        res.add("WARN", "L3", "状态日志未纳入版本库提交（或无法读取 HEAD），未核对是否只追加")
        return
    old = base.stdout
    cur = p.read_text(encoding="utf-8")
    # 旧内容须原样保留为前缀；旧内容无末尾换行时，新增内容必须从新行开始（不得扩写旧末行）
    appended_only = cur == old or (cur.startswith(old) and (old == "" or old.endswith("\n") or cur[len(old)] == "\n"))
    if not appended_only:
        res.add("FAIL", "L2", "状态日志相对 HEAD 不是尾部追加（有删除、改写或在前面插入）；日志只追加")


def check_units(root: Path, cfg: dict, res: Result) -> None:
    d = root / cfg["units_dir"]
    if not d.is_dir():
        res.skipped.append(f"单元记录（无 {cfg['units_dir']}）")
        return
    for unit in sorted(x for x in d.iterdir() if x.is_dir()):
        p = unit / "README.md"
        name = unit.name
        if not p.is_file():
            res.add("FAIL", "U0", f"单元 {name} 缺少 README.md")
            continue
        text = p.read_text(encoding="utf-8")
        hs = headings(text)
        for sec in UNIT_SECTIONS:
            if not any(h.startswith(sec) for h in hs):
                res.add("FAIL", "U1", f"单元 {name} 缺少小节“## {sec}”")
        n = len(content_lines(text))
        if n > cfg["unit_hard_lines"]:
            res.add("FAIL", "U2", f"单元 {name} 正文 {n} 行，超过 {cfg['unit_hard_lines']}；原始证据移到 evidence/")
        elif n > cfg["unit_soft_lines"]:
            res.add("WARN", "U2", f"单元 {name} 正文 {n} 行，超过建议 {cfg['unit_soft_lines']}")
        if not re.search(r"(?:级别|做法)[:：]\s*(?:L[012]|轻量|标准|高保障)", text):
            res.add("WARN", "U3", f"单元 {name} 未标做法（轻量/标准/高保障）")


def check_report(path: Path, cfg: dict, res: Result, root: Path | None = None) -> None:
    if not path.is_file():
        res.add("FAIL", "R0", f"汇报文件不存在：{path}")
        return
    text = path.read_text(encoding="utf-8")
    body = text.split("<details", 1)[0]
    lines = content_lines(body)
    if len(lines) > cfg["report_max_lines"]:
        res.add("WARN", "R1", f"汇报正文 {len(lines)} 行，超过 {cfg['report_max_lines']}；细节放附录")
    for label in REPORT_LABELS:
        if f"**{label}" not in body:
            res.add("WARN", "R2", f"汇报缺少“{label}”")
    hexes = HEX_RE.findall(body)
    if hexes:
        res.add("WARN", "R3", "汇报正文出现提交号/哈希，应移到附录：" + "、".join(hexes[:5]))
    missing = uncovered_tokens(body, load_terms(Path.cwd() if root is None else root, cfg))
    if missing:
        res.add("WARN", "R4", "汇报正文出现未登记的内部代号（不在缩写对照表），请人工确认首次出现处已解释：" + "、".join(missing[:10]))


def run(root: Path, report: Path | None, today: dt.date) -> Result:
    cfg = load_config(root)
    res = Result()
    board_text = check_board(root, cfg, res, today)
    if board_text:
        check_glossary(root, cfg, res, board_text)
    else:
        res.skipped.append("缩写对照（无看板）")
    check_status_log(root, cfg, res)
    check_units(root, cfg, res)
    if report is not None:
        check_report(report, cfg, res, root)
    else:
        res.skipped.append("汇报（未传 --report）")
    return res


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("root", nargs="?", default=".")
    ap.add_argument("--report", type=Path)
    ap.add_argument("--strict", action="store_true")
    ap.add_argument("--today", type=dt.date.fromisoformat, default=dt.date.today())
    modes = ap.add_mutually_exclusive_group()
    modes.add_argument("--quick", action="store_true", help="1 秒内检查当前项目规则入口")
    modes.add_argument("--all", action="store_true", help="扫描所有项目的规则入口与资源副本")
    ap.add_argument("--projects-root", type=Path, help="项目父目录（默认 FLOW_CHECK_PROJECTS_ROOT 或 ~/Documents/Project）")
    ap.add_argument("--library", type=Path, help="资源库（默认 AGENTS_LIBRARY 或 ~/.agents/library）")
    a = ap.parse_args(argv)
    if a.quick or a.all:
        from quick_check import run_all, run_quick

        if a.quick:
            return run_quick(Path(a.root), a.projects_root, a.library)
        return run_all(a.projects_root, a.library)
    res = run(Path(a.root).resolve(), a.report, a.today)
    for level, code, msg in res.items:
        print(f"{level} [{code}] {msg}")
    f, w = res.count("FAIL"), res.count("WARN")
    if res.skipped:
        print("未检查：" + "；".join(res.skipped))
    print(f"flow-check：FAIL {f} / WARN {w}" + ("（已执行的静态检查未发现问题）" if not f and not w else ""))
    print("说明：启发式静态检查，不证明授权、独立性或证据真实。")
    return 1 if f or (a.strict and w) else 0


if __name__ == "__main__":
    sys.exit(main())
