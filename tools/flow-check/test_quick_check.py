"""入口检查的隔离测试：仅使用临时项目与资源库，不启动浏览器、不联网。"""
import subprocess
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import flow_check as fc
import quick_check as qc


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "projects" / "示例"
    root.mkdir(parents=True)
    (root / "AGENTS.md").write_text("# 示例\n## 选用资源\n- 无\n", encoding="utf-8")
    (root / "CLAUDE.md").write_text("<!-- 入口 -->\n\n@AGENTS.md\n", encoding="utf-8")
    return root


def quick(project, *args):
    return fc.main([str(project), "--quick", "--projects-root", str(project.parent), *args])


def test_quick_good_is_silent_and_no_git_scan_or_dev_flow(project, monkeypatch, capsys):
    def forbidden(*args, **kwargs):
        raise AssertionError("快速模式不得调用 git、遍历目录或读取流程记录")

    monkeypatch.setattr(subprocess, "run", forbidden)
    monkeypatch.setattr(qc.os, "walk", forbidden)
    monkeypatch.setattr(Path, "iterdir", forbidden)
    monkeypatch.setattr(fc, "load_config", forbidden)
    (project / ".dev-flow").mkdir()
    (project / ".dev-flow/flow-check.json").write_text("invalid json")
    assert quick(project) == 0
    assert capsys.readouterr().out == ""


def test_quick_outside_and_projects_parent_are_skipped(project, capsys):
    assert quick(project.parent.parent, "--projects-root", str(project.parent)) == 0
    assert quick(project.parent, "--projects-root", str(project.parent)) == 0
    assert capsys.readouterr().out == ""


def test_quick_from_nested_cwd_finds_first_level_project(project, monkeypatch, capsys):
    child = project / "src" / "nested"
    child.mkdir(parents=True)
    monkeypatch.chdir(child)
    monkeypatch.setenv("FLOW_CHECK_PROJECTS_ROOT", str(project.parent))
    (project / "AGENTS.md").unlink()
    assert fc.main(["--quick"]) == 1
    assert capsys.readouterr().out == "[规则检查] 示例：缺少 AGENTS.md\n"


def test_quick_missing_agents(project, capsys):
    (project / "AGENTS.md").unlink()
    assert quick(project) == 1
    assert "缺少 AGENTS.md" in capsys.readouterr().out


def test_quick_custom_claude_counts_lines_ignoring_html_comments(project, capsys):
    (project / "CLAUDE.md").write_text(
        "<!--\n旧说明\n-->\n@AGENTS.md\n\n项目约束 <!-- 行内说明 -->\n另一个约束\n", encoding="utf-8")
    assert quick(project) == 1
    out = capsys.readouterr().out
    assert "CLAUDE.md" in out and "自定内容 2 行" in out


def test_quick_claude_missing_ok_but_empty_or_repeated_import_warns(project, capsys):
    claude = project / "CLAUDE.md"
    claude.unlink()
    assert quick(project) == 0
    assert capsys.readouterr().out == ""
    for text in ("", "<!-- only comment -->", "@AGENTS.md\n@AGENTS.md\n"):
        claude.write_text(text)
        assert quick(project) == 1
        assert "CLAUDE.md" in capsys.readouterr().out


@pytest.mark.parametrize("text", ["差异\n" * 61, "大" * 2049])
def test_quick_agents_line_and_byte_limits(project, text, capsys):
    (project / "AGENTS.md").write_text(text, encoding="utf-8")
    assert quick(project) == 1
    assert "AGENTS.md 超限" in capsys.readouterr().out


def test_quick_size_boundaries_and_comments(project, capsys):
    agents = project / "AGENTS.md"
    for text in ("差异\n" * 60, "a" * 6144, "<!--\n" + "注释\n" * 65 + "-->\n项目差异\n"):
        agents.write_text(text, encoding="utf-8")
        assert quick(project) == 0
        assert capsys.readouterr().out == ""


@pytest.mark.parametrize("entry", ["AGENTS.md", "CLAUDE.md"])
def test_quick_global_markers_each_entry_and_max_three_hits(project, entry, capsys):
    (project / entry).write_text("\n".join(qc.markers()[:4]), encoding="utf-8")
    assert quick(project) == 1
    out = capsys.readouterr().out
    assert "疑似复制全局条款" in out
    for phrase in qc.markers()[:3]:
        assert phrase in out
    assert qc.markers()[3] not in out


def test_quick_marker_comment_lines_are_not_markers(project, monkeypatch, capsys):
    real_read = Path.read_text

    def read(path, *args, **kwargs):
        if path.name == "global-markers.txt":
            return "# 仅作注释\n\n不启动新的 Chrome\n"
        return real_read(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", read)
    (project / "AGENTS.md").write_text("# 仅作注释\n", encoding="utf-8")
    assert quick(project) == 0
    assert capsys.readouterr().out == ""


def test_quick_missing_resource_only_in_selected_section(project, tmp_path, capsys):
    (project / "AGENTS.md").write_text(
        "## 选用资源\n<!--\n- hidden/example v1\n-->\n- 无\n- tokens/team v2.1\n"
        "### 补充\n<!-- - ignored/example v1 -->\n## 其他\n- ignored/example v1\n", encoding="utf-8")
    assert quick(project, "--library", str(tmp_path / "library")) == 1
    out = capsys.readouterr().out
    assert "资源缺失：tokens/team/v2.1" in out
    assert "ignored" not in out and "hidden" not in out


def test_quick_existing_resource_and_cli_over_env(project, tmp_path, monkeypatch, capsys):
    library = tmp_path / "library"
    (library / "tokens/team/v2").mkdir(parents=True)
    (project / "AGENTS.md").write_text("## 选用资源\n- tokens/team v2\n", encoding="utf-8")
    monkeypatch.setenv("AGENTS_LIBRARY", str(library))
    monkeypatch.setenv("FLOW_CHECK_PROJECTS_ROOT", str(project.parent))
    assert fc.main([str(project), "--quick"]) == 0
    assert capsys.readouterr().out == ""
    assert quick(project, "--library", str(tmp_path / "missing")) == 1
    assert "资源缺失" in capsys.readouterr().out
    monkeypatch.setenv("FLOW_CHECK_PROJECTS_ROOT", str(tmp_path / "other"))
    assert quick(project, "--library", str(library)) == 0
    assert capsys.readouterr().out == ""


def test_quick_default_paths_use_home(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("FLOW_CHECK_PROJECTS_ROOT", raising=False)
    monkeypatch.delenv("AGENTS_LIBRARY", raising=False)
    project = tmp_path / "Documents/Project/demo"
    project.mkdir(parents=True)
    (project / "AGENTS.md").write_text("## 选用资源\n- tokens/team v2\n")
    (tmp_path / ".agents/library/tokens/team/v2").mkdir(parents=True)
    assert fc.main([str(project), "--quick"]) == 0
    assert capsys.readouterr().out == ""


def test_quick_truncates_to_three_lines(project, capsys):
    (project / "AGENTS.md").write_text(
        "# 差异\n" * 61 + "用户逐步确认\n## 选用资源\n- tokens/team v2\n", encoding="utf-8")
    (project / "CLAUDE.md").write_text("自写规则\n", encoding="utf-8")
    assert quick(project) == 1
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 3
    assert all(line.startswith("[规则检查] 示例：") for line in lines)
    assert lines[2] == "[规则检查] 示例：另有 2 项，运行 flow-check --all 查看"


def test_quick_timeout_injected_budget(project, monkeypatch, capsys):
    monkeypatch.setattr(qc, "QUICK_BUDGET_SECONDS", 1e-12)
    assert quick(project) == 2
    assert "未检查（超时）" in capsys.readouterr().out


@pytest.mark.skipif(not hasattr(qc.signal, "setitimer"), reason="POSIX 定时中断")
def test_quick_interrupts_slow_read_and_restores_alarm(project, monkeypatch, capsys):
    old_handler = qc.signal.getsignal(qc.signal.SIGALRM)

    def slow(*args, **kwargs):
        time.sleep(0.5)

    monkeypatch.setattr(qc, "read_entry", slow)
    started = time.monotonic()
    assert qc.run_quick(project, project.parent, budget=0.03) == 2
    assert time.monotonic() - started < 0.4
    assert capsys.readouterr().out == "[规则检查] 示例：未检查（超时）\n"
    assert qc.signal.getsignal(qc.signal.SIGALRM) == old_handler
    assert qc.signal.getitimer(qc.signal.ITIMER_REAL) == (0.0, 0.0)


def test_quick_exception_exit_two_without_traceback(project, monkeypatch, capsys):
    def denied(*args, **kwargs):
        raise PermissionError("拒绝读取\n第二行")

    monkeypatch.setattr(qc, "read_entry", denied)
    assert quick(project) == 2
    captured = capsys.readouterr()
    assert captured.out == "[规则检查] 未检查（错误：拒绝读取 第二行）\n"
    assert captured.err == ""


def test_quick_invalid_utf8_is_unchecked(project, capsys):
    (project / "AGENTS.md").write_bytes(b"\xff")
    assert quick(project) == 2
    assert "未检查（错误：" in capsys.readouterr().out


def test_all_table_detects_copied_body_change(project, tmp_path, capsys):
    library = tmp_path / "library"
    source = library / "tokens/team/v2/tokens.css"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"/* original first line must be compared */\nbody\n")
    copy = project / "tokens.css"
    header = "/* 来源 library/tokens/team/v2/tokens.css */\n".encode()
    copy.write_bytes(header + source.read_bytes())
    args = ["--all", "--projects-root", str(project.parent), "--library", str(library)]
    assert fc.main(args) == 0
    out = capsys.readouterr().out
    assert "| 项目 | 入口 | 大小 | 复制条款 | 资源 | 副本一致 |" in out
    assert "| 示例 | 通过 | 通过 | 通过 | 通过 | 通过 |" in out
    assert out.endswith("汇总：1 个项目，通过 1，告警 0，未检查 0。\n")
    copy.write_bytes(header + b"changed\n")
    assert fc.main(args) == 1
    assert "副本不一致：tokens.css" in capsys.readouterr().out


def test_all_exclusions_no_hidden_projects_files_or_symlink_recursion(project, tmp_path, monkeypatch, capsys):
    hidden = project.parent / ".hidden"
    hidden.mkdir()
    (project.parent / "not-a-project.txt").write_text("file")
    excluded_files = []
    for folder in qc.EXCLUDED_DIRS:
        (project / folder).mkdir()
        file = project / folder / "copy.md"
        file.write_text("来源 library/missing\nchanged")
        excluded_files.append(file)
    (project / "external-link").symlink_to(hidden, target_is_directory=True)
    real_open = Path.open

    def opened(path, *args, **kwargs):
        assert path not in excluded_files
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", opened)
    assert fc.main(["--all", "--projects-root", str(project.parent)]) == 0
    out = capsys.readouterr().out
    assert ".hidden" not in out and "not-a-project" not in out
    assert "汇总：1 个项目，通过 1" in out


def test_all_missing_source_and_binary_or_second_line_marker(project, tmp_path, capsys):
    (project / "copy.md").write_text("# 来源 library/missing.md\nbody\n", encoding="utf-8")
    (project / "binary.bin").write_bytes(b"\x00\xff " + "来源 library/missing\n".encode())
    (project / "plain.txt").write_text("not a copy\n来源 library/second-line\n", encoding="utf-8")
    assert fc.main(["--all", "--projects-root", str(project.parent), "--library", str(tmp_path)]) == 1
    out = capsys.readouterr().out
    assert "副本来源缺失：copy.md" in out
    assert "binary.bin" not in out and "second-line" not in out


def test_all_unmarked_files_read_first_line_only(project, monkeypatch, capsys):
    (project / "large.txt").write_text("plain first line\n" + "body\n" * 100)
    real_open = Path.open

    class FirstLineOnly:
        def __init__(self, file):
            self.file = file

        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.file.close()

        def readline(self):
            return self.file.readline()

        def read(self, *args):
            raise AssertionError("不得读无来源文件正文")

    def opened(path, *args, **kwargs):
        file = real_open(path, *args, **kwargs)
        return FirstLineOnly(file) if path.name == "large.txt" else file

    monkeypatch.setattr(Path, "open", opened)
    assert fc.main(["--all", "--projects-root", str(project.parent)]) == 0
    assert "未检查" not in capsys.readouterr().out.splitlines()[-2]


def test_all_file_limit_reports_partial_warning(project, capsys):
    for index in range(4999):
        (project / f"file-{index:04}.txt").write_text("plain\n")
    assert fc.main(["--all", "--projects-root", str(project.parent)]) == 1
    out = capsys.readouterr().out
    assert "部分检查（前 5000 个文件）" in out
    assert out.endswith("汇总：1 个项目，通过 0，告警 1，未检查 0。\n")


@pytest.mark.parametrize("folder", [".dev-flow", ".artifacts", "outputs", "output", "storage"])
def test_all_record_and_output_copies_are_excluded(project, folder, capsys):
    directory = project / folder / "nested"
    directory.mkdir(parents=True)
    (directory / "copy.md").write_text("来源 library/missing\nchanged\n")
    assert fc.main(["--all", "--projects-root", str(project.parent)]) == 0
    assert capsys.readouterr().out.endswith("汇总：1 个项目，通过 1，告警 0，未检查 0。\n")


def test_all_warning_and_read_error_count_independently(project, monkeypatch, capsys):
    (project / "CLAUDE.md").write_text("custom rule\n")

    def walk(*args, **kwargs):
        kwargs["onerror"](PermissionError("无法遍历"))

    monkeypatch.setattr(qc.os, "walk", walk)
    assert fc.main(["--all", "--projects-root", str(project.parent)]) == 2
    out = capsys.readouterr().out
    assert "自定内容 1 行" in out
    assert "未检查（错误：无法遍历）" in out
    assert out.endswith("汇总：1 个项目，通过 0，告警 1，未检查 1。\n")


def test_all_project_read_error_continues_remaining_projects(project, monkeypatch, capsys):
    bad = project.parent / "a-bad"
    bad.mkdir()
    real_read = qc.read_entry

    def read(path):
        if path.parent == bad:
            raise PermissionError("拒绝读取")
        return real_read(path)

    monkeypatch.setattr(qc, "read_entry", read)
    assert fc.main(["--all", "--projects-root", str(project.parent)]) == 2
    out = capsys.readouterr().out
    assert "a-bad | 未检查" in out
    assert "| 示例 | 通过 |" in out
    assert "汇总：2 个项目，通过 1，告警 0，未检查 1" in out


def test_all_walk_read_error_is_unchecked(project, monkeypatch, capsys):
    def walk(*args, **kwargs):
        kwargs["onerror"](PermissionError("无法遍历"))

    monkeypatch.setattr(qc.os, "walk", walk)
    assert fc.main(["--all", "--projects-root", str(project.parent)]) == 2
    assert "未检查（错误：无法遍历）" in capsys.readouterr().out


def test_all_missing_projects_root_reports_unchecked(tmp_path, capsys):
    assert fc.main(["--all", "--projects-root", str(tmp_path / "missing")]) == 2
    assert "| 未检查 |" in capsys.readouterr().out


def test_all_empty_root_passes(tmp_path, capsys):
    assert fc.main(["--all", "--projects-root", str(tmp_path)]) == 0
    assert "汇总：0 个项目，通过 0，告警 0，未检查 0" in capsys.readouterr().out


def test_all_checks_q1_to_q4_and_escapes_table(project, tmp_path, capsys):
    (project / "CLAUDE.md").write_text("custom | rule\n")
    (project / "AGENTS.md").write_text(
        "差异\n" * 61 + "不启动新的 Chrome\n## 选用资源\n- tokens/team v2\n", encoding="utf-8")
    assert fc.main(["--all", "--projects-root", str(project.parent), "--library", str(tmp_path)]) == 1
    out = capsys.readouterr().out
    assert all(word in out for word in ("自定内容", "超限", "疑似复制全局条款", "资源缺失"))
    assert qc.cell("one|two\nthree") == "one\\|two three"


def test_library_path_traversal_is_unchecked(project, tmp_path, capsys):
    (project / "copy.md").write_text("来源 library/../outside\nbody\n", encoding="utf-8")
    assert fc.main(["--all", "--projects-root", str(project.parent), "--library", str(tmp_path)]) == 2
    assert "资源路径超出 library" in capsys.readouterr().out
