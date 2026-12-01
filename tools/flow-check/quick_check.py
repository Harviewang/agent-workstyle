"""项目入口检查；与原有交付检查隔离，只读、仅标准库，不调用 git。"""
from __future__ import annotations

import os
import re
import signal
import stat
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

QUICK_BUDGET_SECONDS = 1.0
MAX_FILES = 5000
EXCLUDED_DIRS = {".git", ".worktrees", "node_modules", "dist", "build", ".venv", "__pycache__",
                 ".dev-flow", ".artifacts", "outputs", "output", "storage"}
COMMENT_RE = re.compile(r"<!--.*?(?:-->|\Z)", re.S)
RESOURCE_RE = re.compile(r"^\s*-\s+([^/\s]+)/([^/\s]+)\s+v([^/\s]+)\s*$")
SOURCE_RE = re.compile(r"来源\s+library/([^\s<>\"'`]+)")


@dataclass
class Checks:
    columns: list[list[str]] = field(default_factory=lambda: [[] for _ in range(5)])
    incomplete: bool = False
    has_warnings: bool = False

    def warn(self, column: int, message: str) -> None:
        self.columns[column].append(message)
        self.has_warnings = True

    def problems(self) -> list[str]:
        return [message for column in self.columns for message in column]


def projects_path(value: Path | None) -> Path:
    return Path(value if value is not None else os.environ.get(
        "FLOW_CHECK_PROJECTS_ROOT", "~/Documents/Project")).expanduser().resolve()


def library_path(value: Path | None) -> Path:
    return Path(value if value is not None else os.environ.get(
        "AGENTS_LIBRARY", "~/.agents/library")).expanduser().resolve()


def brief(error: Exception) -> str:
    # 异常消息和路径也可能含换行；保持钩子输出为单行。
    return " ".join(str(error).split())[:180] or type(error).__name__


def one_line(text: str) -> str:
    return " ".join(text.splitlines())


@contextmanager
def time_budget(seconds: float):
    """单调时钟核对预算；POSIX 主线程同时中断阻塞读取，不留后台线程。"""
    started = time.monotonic()
    deadline = started + seconds

    def check():
        if time.monotonic() >= deadline:
            raise TimeoutError("超时")

    def expired(signum, frame):
        raise TimeoutError("超时")

    check()
    use_alarm = (hasattr(signal, "setitimer")
                 and threading.current_thread() is threading.main_thread())
    previous_handler = previous_timer = None
    if use_alarm:
        previous_handler = signal.getsignal(signal.SIGALRM)
        previous_timer = signal.getitimer(signal.ITIMER_REAL)
        signal.signal(signal.SIGALRM, expired)
        signal.setitimer(signal.ITIMER_REAL, max(deadline - time.monotonic(), 1e-9))
    try:
        yield check
        check()
    finally:
        if use_alarm:
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, previous_handler)
            delay, interval = previous_timer
            if delay or interval:
                remaining = max(delay - (time.monotonic() - started), 1e-9) if delay else 0
                signal.setitimer(signal.ITIMER_REAL, remaining, interval)


def visible(text: str) -> str:
    return COMMENT_RE.sub("", text)


def effective_lines(text: str) -> list[str]:
    return [line.strip() for line in visible(text).splitlines() if line.strip()]


def read_entry(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        # 悬空链接是读取失败，不能当成缺文件后继续报告检查完成。
        if path.is_symlink():
            raise
        return None


def markers() -> list[str]:
    text = Path(__file__).with_name("global-markers.txt").read_text(encoding="utf-8")
    return [line.strip() for line in text.splitlines()
            if line.strip() and not line.lstrip().startswith("#")]


def selected_resources(text: str):
    in_section = False
    for line in visible(text).splitlines():
        heading = re.match(r"^\s*(#{1,6})\s+(.+?)\s*#*\s*$", line)
        if heading:
            level, title = len(heading[1]), heading[2]
            if level <= 2:
                in_section = level == 2 and title == "选用资源"
            continue
        if in_section:
            match = RESOURCE_RE.fullmatch(line)
            if match:
                yield match.groups()


def within_library(library: Path, relative: str) -> Path:
    target = (library / relative).resolve()
    if not target.is_relative_to(library) or target == library:
        raise ValueError(f"资源路径超出 library：{relative}")
    return target


def check_entries(project: Path, library: Path, phrases: list[str], tick=lambda: None) -> Checks:
    result = Checks()
    texts = {}
    for name in ("AGENTS.md", "CLAUDE.md"):
        tick()
        data = read_entry(project / name)
        if data is None:
            if name == "AGENTS.md":
                result.warn(0, "缺少 AGENTS.md")
            continue
        text = data.decode("utf-8-sig")
        texts[name] = text
        lines = effective_lines(text)
        if name == "CLAUDE.md" and lines != ["@AGENTS.md"]:
            custom = sum(line != "@AGENTS.md" for line in lines)
            result.warn(0, f"CLAUDE.md 不只是一行 @AGENTS.md（自定内容 {custom} 行）")
        if name == "AGENTS.md" and (len(lines) > 60 or len(data) > 6144):
            result.warn(1, f"AGENTS.md 超限：有效 {len(lines)} 行 / {len(data)} 字节（上限 60 行 / 6144 字节）")
    tick()
    hits = [phrase for phrase in phrases if any(phrase in text for text in texts.values())]
    if hits:
        result.warn(2, "疑似复制全局条款：" + "、".join(hits[:3]))
    for category, name, version in selected_resources(texts.get("AGENTS.md", "")):
        tick()
        relative = f"{category}/{name}/v{version}"
        if not within_library(library, relative).is_dir():
            result.warn(3, f"资源缺失：{relative}")
    tick()
    return result


def current_project(root: Path, parent: Path) -> Path | None:
    try:
        relative = root.expanduser().resolve().relative_to(parent)
    except ValueError:
        return None
    return parent / relative.parts[0] if relative.parts else None


def run_quick(root: Path, parent: Path | None = None, library: Path | None = None,
              *, budget: float | None = None) -> int:
    project = None
    try:
        with time_budget(QUICK_BUDGET_SECONDS if budget is None else budget) as tick:
            project = current_project(root, projects_path(parent))
            if project is None:
                return 0
            if not project.is_dir():
                raise FileNotFoundError(f"项目目录不存在：{project}")
            result = check_entries(project, library_path(library), markers(), tick)
        problems = result.problems()
        lines = problems if len(problems) <= 3 else problems[:2] + [
            f"另有 {len(problems) - 2} 项，运行 flow-check --all 查看"]
        for problem in lines:
            print(f"[规则检查] {one_line(project.name)}：{one_line(problem)}")
        return int(bool(problems))
    except TimeoutError:
        name = one_line(project.name) if project is not None else one_line(root.name or Path.cwd().name)
        print(f"[规则检查] {name}：未检查（超时）")
    except Exception as error:
        print(f"[规则检查] 未检查（错误：{brief(error)}）")
    return 2


def walk_error(error: OSError) -> None:
    raise error


def check_copies(project: Path, library: Path, result: Checks) -> None:
    count = 0
    for directory, dirs, files in os.walk(project, onerror=walk_error, followlinks=False):
        base = Path(directory)
        dirs[:] = sorted(name for name in dirs
                         if name not in EXCLUDED_DIRS and not (base / name).is_symlink())
        for name in sorted(files):
            path = base / name
            if not stat.S_ISREG(path.lstat().st_mode):
                continue
            if count >= MAX_FILES:
                result.warn(4, f"部分检查（前 {MAX_FILES} 个文件）")
                return
            count += 1
            with path.open("rb") as copy:
                first = copy.readline()
                try:
                    line = first.decode("utf-8-sig")
                except UnicodeDecodeError:
                    continue
                if "\0" in line:
                    continue
                match = SOURCE_RE.search(line)
                if not match:
                    continue
                relative = match[1]
                source = within_library(library, relative)
                display = path.relative_to(project).as_posix()
                try:
                    with source.open("rb") as original:
                        # 只对命中来源首行的副本读正文；逐块比较避免把大文件整份载入。
                        while True:
                            chunk = copy.read(65536)
                            if chunk != original.read(65536):
                                result.warn(4, f"副本不一致：{display}（library/{relative}）")
                                break
                            if not chunk:
                                break
                except FileNotFoundError:
                    result.warn(4, f"副本来源缺失：{display}（library/{relative}）")


def cell(text: str) -> str:
    return one_line(text).replace("|", "\\|")


def run_all(parent: Path | None = None, library: Path | None = None) -> int:
    print("| 项目 | 入口 | 大小 | 复制条款 | 资源 | 副本一致 |")
    print("| --- | --- | --- | --- | --- | --- |")
    total = passed = warned = incomplete = 0
    try:
        parent, library = projects_path(parent), library_path(library)
        phrases = markers()
        projects = sorted(p for p in parent.iterdir() if not p.name.startswith(".") and p.is_dir())
        for project in projects:
            total += 1
            result = None
            try:
                result = check_entries(project, library, phrases)
                check_copies(project, library, result)
            except Exception as error:
                if result is None:
                    result = Checks([[f"未检查（错误：{brief(error)}）"] for _ in range(5)], True)
                else:
                    result.columns[4].append(f"未检查（错误：{brief(error)}）")
                    result.incomplete = True
            if result.incomplete:
                incomplete += 1
            if result.has_warnings:
                warned += 1
            if not result.incomplete and not result.has_warnings:
                passed += 1
            columns = ["；".join(column) if column else "通过" for column in result.columns]
            print("| " + " | ".join(cell(value) for value in [project.name, *columns]) + " |")
    except Exception as error:
        print(f"| 未检查 | {cell(brief(error))} | 未检查 | 未检查 | 未检查 | 未检查 |")
        incomplete += 1
    print(f"汇总：{total} 个项目，通过 {passed}，告警 {warned}，未检查 {incomplete}。")
    return 2 if incomplete else 1 if warned else 0
