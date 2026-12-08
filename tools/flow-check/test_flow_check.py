import datetime as dt
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import flow_check as fc  # noqa: E402

TODAY = dt.date(2026, 11, 10)
GOOD_BOARD = """# 示例 状态看板

更新于 2026-11-10 ｜ 历史见 status-log.md

## 生产现状

| 系统 | 版本 | 状态 |
|---|---|---|
| 页面 | a885ed4 | 正常 |

## 进行中

- U8a-5S 构建镜像，负责 Codex

## 下一步

1. 真实回放

## 待你决定

- 无

## 入口

- 决策台账
"""
GLOSSARY = """| 代号 | 含义 |
|---|---|
| U8a | 平台化第八批 |
"""


def make(tmp: Path, board=GOOD_BOARD, glossary=GLOSSARY, log="# 状态日志\n"):
    d = tmp / ".dev-flow"
    d.mkdir(parents=True, exist_ok=True)
    if board is not None:
        (d / "README.md").write_text(board, encoding="utf-8")
    if glossary is not None:
        (d / "glossary.md").write_text(glossary, encoding="utf-8")
    if log is not None:
        (d / "status-log.md").write_text(log, encoding="utf-8")
    return tmp


def git_commit(root):
    run = lambda *a: subprocess.run(["git", "-C", str(root), *a], check=True, capture_output=True)
    if not (root / ".git").exists():
        run("init", "-q")
    run("add", "-A")
    run("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "c", "--allow-empty")
    return root


def codes(res, level=None):
    return {c for lv, c, _ in res.items if level is None or lv == level}


def test_good_project_passes(tmp_path):
    res = fc.run(git_commit(make(tmp_path)), None, TODAY)
    assert res.items == []


def test_missing_board_fails(tmp_path):
    res = fc.run(make(tmp_path, board=None), None, TODAY)
    assert "B1" in codes(res, "FAIL")


def test_missing_section_and_date_fail(tmp_path):
    board = GOOD_BOARD.replace("更新于 2026-11-10", "").replace("## 待你决定", "## 其他")
    res = fc.run(make(tmp_path, board=board), None, TODAY)
    assert {"B2", "B3"} <= codes(res, "FAIL")


def test_stacked_history_board_fails(tmp_path):
    para = "**2026-10-30 短轮续作（5R）**：" + "很长的叙述，" * 80 + "以本段为准。"
    board = GOOD_BOARD + "\n".join([para] * 3) + "\n" + "\n".join(f"- 条目{i}" for i in range(70))
    res = fc.run(make(tmp_path, board=board), None, TODAY)
    assert {"B4", "B5", "B6"} <= codes(res, "FAIL")


def test_stale_board_warns(tmp_path):
    res = fc.run(make(tmp_path), None, dt.date(2026, 12, 31))
    assert "B7" in codes(res, "WARN")


def test_unexplained_codes_warn_and_prefix_family_covers(tmp_path):
    board = GOOD_BOARD.replace("1. 真实回放", "1. 按 DEC-4 和 E-66 推进 U8a-5T")
    res = fc.run(make(tmp_path, board=board), None, TODAY)
    msg = [m for _, c, m in res.items if c == "G2"][0]
    assert "DEC-4" in msg and "E-66" in msg and "U8a" not in msg


def test_commit_hash_not_treated_as_code(tmp_path):
    res = fc.run(make(tmp_path), None, TODAY)
    assert "G2" not in codes(res)


def test_missing_glossary_and_log_warn(tmp_path):
    res = fc.run(make(tmp_path, glossary=None, log=None), None, TODAY)
    assert {"G1", "L1"} <= codes(res, "WARN")


def test_status_log_edit_detected(tmp_path):
    root = git_commit(make(tmp_path, log="# 日志\n- 10-30 原记录\n"))
    (root / ".dev-flow/status-log.md").write_text("# 日志\n- 10-30 改写后的记录\n", encoding="utf-8")
    assert "L2" in codes(fc.run(root, None, TODAY), "FAIL")
    (root / ".dev-flow/status-log.md").write_text("# 日志\n- 10-30 原记录\n- 11-10 新增\n", encoding="utf-8")
    assert "L2" not in codes(fc.run(root, None, TODAY))


def test_unit_checks(tmp_path):
    root = make(tmp_path)
    u = root / ".dev-flow/units/20261110-x"
    u.mkdir(parents=True)
    (u / "README.md").write_text("# x\n\n## 任务书\n\n" + "- 行\n" * 300, encoding="utf-8")
    res = fc.run(root, None, TODAY)
    assert {"U1", "U2"} <= codes(res, "FAIL") and "U3" in codes(res, "WARN")
    (u / "README.md").write_text(
        "# x\n级别：L0\n## 任务书\n## 用户确认\n## 独立检查\n## 交付状态\n", encoding="utf-8")
    assert not codes(fc.run(root, None, TODAY)) & {"U0", "U1", "U2", "U3"}
    (u / "README.md").write_text(
        "# x\n做法：标准\n## 任务书\n## 用户确认\n## 独立检查\n## 交付状态\n", encoding="utf-8")
    assert "U3" not in codes(fc.run(root, None, TODAY))
    (u / "README.md").write_text(
        "# x\n做法：随便\n## 任务书\n## 用户确认\n## 独立检查\n## 交付状态\n", encoding="utf-8")
    assert "U3" in codes(fc.run(root, None, TODAY), "WARN")


def test_report_checks(tmp_path):
    root = make(tmp_path)
    bad = tmp_path / "bad.md"
    bad.write_text("做完了，提交 4c4e28b。\n" + "细节\n" * 20, encoding="utf-8")
    res = fc.run(root, bad, TODAY)
    assert {"R1", "R2", "R3"} <= codes(res, "WARN")
    good = tmp_path / "good.md"
    good.write_text("**结论**：好了\n\n**需要你做什么**：无\n\n**状态**：已修改 ✓\n\n"
                    "<details><summary>附录</summary>\n4c4e28b\n</details>\n", encoding="utf-8")
    assert not codes(fc.run(root, good, TODAY)) & {"R1", "R2", "R3"}


def test_config_overrides_paths(tmp_path):
    root = make(tmp_path, glossary=None)
    (root / "docs").mkdir()
    (root / "docs/缩写.md").write_text(GLOSSARY, encoding="utf-8")
    (root / ".dev-flow/flow-check.json").write_text('{"glossary": "docs/缩写.md"}', encoding="utf-8")
    assert "G1" not in codes(fc.run(root, None, TODAY))


def test_exit_codes(tmp_path):
    root = make(tmp_path, glossary=None)
    assert fc.main([str(root), "--today", "2026-11-10"]) == 0
    assert fc.main([str(root), "--today", "2026-11-10", "--strict"]) == 1
    assert fc.main([str(make(tmp_path / "b", board=None))]) == 1


def test_log_prepend_and_separator_deletion_fail(tmp_path):
    root = git_commit(make(tmp_path, log="# 日志\n\n---\n- 10-30 原记录\n"))
    log = root / ".dev-flow/status-log.md"
    log.write_text("- 11-10 插到前面\n# 日志\n\n---\n- 10-30 原记录\n", encoding="utf-8")
    assert "L2" in codes(fc.run(root, None, TODAY), "FAIL")
    log.write_text("# 日志\n\n- 10-30 原记录\n", encoding="utf-8")
    assert "L2" in codes(fc.run(root, None, TODAY), "FAIL")


def test_log_without_git_is_reported_not_silently_passed(tmp_path):
    res = fc.run(make(tmp_path), None, TODAY)
    assert "L3" in codes(res, "WARN")


def test_common_terms_and_plain_numbers_not_flagged(tmp_path):
    board = GOOD_BOARD.replace("1. 真实回放", "1. 支持 HTTP2、ISO9001、UTF-8，日期 20261110，数量 1000000")
    res = fc.run(git_commit(make(tmp_path, board=board)), None, TODAY)
    assert "G2" not in codes(res)
    assert fc.HEX_RE.findall("20261110 1000000 deadbee") == []
    assert fc.HEX_RE.findall("提交 4c4e28b") == ["4c4e28b"]


def test_long_link_and_comment_not_counted_as_paragraph(tmp_path):
    link = "[说明](https://example.com/" + "a" * 420 + ")"
    board = GOOD_BOARD.replace("- 决策台账", "- " + link) + "<!-- " + "注释" * 300 + " -->\n"
    res = fc.run(git_commit(make(tmp_path, board=board)), None, TODAY)
    assert "B5" not in codes(res)


def test_short_stacked_history_warns(tmp_path):
    board = GOOD_BOARD.replace("1. 真实回放", "**2026-10-30** 5R 完成\n**2026-10-29** 5Q 完成\n- 2026-10-28 5P 阻断")
    res = fc.run(git_commit(make(tmp_path, board=board)), None, TODAY)
    assert "B8" in codes(res, "WARN")


def test_report_flags_unexplained_codes(tmp_path):
    root = make(tmp_path)
    r = tmp_path / "r.md"
    r.write_text("**结论**：按 DEC-4 完成 U8a-5K\n**需要你做什么**：无\n**状态**：✓\n", encoding="utf-8")
    msg = [m for _, c, m in fc.run(root, r, TODAY).items if c == "R4"][0]
    assert "DEC-4" in msg and "U8a" not in msg


def test_log_last_line_rewrite_and_newline_removal_fail(tmp_path):
    root = git_commit(make(tmp_path, log="# 日志\n- 已批准：测试\n"))
    log = root / ".dev-flow/status-log.md"
    log.write_text("# 日志\n- 已批准：测试、部署生产\n", encoding="utf-8")
    assert "L2" in codes(fc.run(root, None, TODAY), "FAIL")
    log.write_text("# 日志\n- 已批准：测试", encoding="utf-8")
    assert "L2" in codes(fc.run(root, None, TODAY), "FAIL")
    log.write_text("# 日志\n- 已批准：测试\n- 11-10 新增\n", encoding="utf-8")
    assert "L2" not in codes(fc.run(root, None, TODAY))


def test_log_without_trailing_newline_must_append_on_new_line(tmp_path):
    root = git_commit(make(tmp_path, log="# 日志\n- 已批准：测试"))
    log = root / ".dev-flow/status-log.md"
    log.write_text("# 日志\n- 已批准：测试、部署生产\n", encoding="utf-8")
    assert "L2" in codes(fc.run(root, None, TODAY), "FAIL")
    log.write_text("# 日志\n- 已批准：测试\n- 新增\n", encoding="utf-8")
    assert "L2" not in codes(fc.run(root, None, TODAY))
