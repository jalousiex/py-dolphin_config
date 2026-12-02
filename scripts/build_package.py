#!/usr/bin/env python3
"""构建 dolphin-config 的 wheel（可选连依赖打成离线 ZIP），并校验包内容。

用法:
    python scripts/build_package.py                # 只出主包 wheel，并跑内容断言
    python scripts/build_package.py --with-deps    # 连运行依赖一起打 ZIP（离线分发）
    python scripts/build_package.py 0.1.1          # 指定新版本号后再构建

构建命令（S23 起工具链统一为 **uv**，不再走 pip）：
    uv build --wheel --out-dir <wheelhouse>
产物落在 ``scripts/output/wheels/``（被 `.gitignore` 的 ``output/`` 规则覆盖，不入库）。

与参考项目 ``py-sqlfmt_ext/scripts/build_package.py`` 的差异 —— **多了 wheel 内容断言**
（见 :func:`_check_wheel`）：本项目曾经是 ``api/`` ``config/`` ``utils/`` 三个扁平顶层包，
且 ``config/cache/*.json`` 是已入库的运行期缓存。打包配置一旦被改错，wheel 会重新污染
site-packages 的通用名、或把缓存与字节码一起发出去 —— 这类错误**装完才暴露**。
断言把它变成构建期的硬错误（对应计划硬约束 C3）。

> **`uv` 必须在 PATH 上**（本机 ``C:\\Users\\<你>\\.local\\bin\\uv.exe``）。缺它直接报错给指引，
> **不回落 pip** —— 回落会让「构建到底用哪套工具」变成看环境而定，断言跑在哪个产物上就说不清了。

**唯一保留 pip 的步骤是 `--with-deps` 的依赖抓取**（见 :func:`_download_deps`）：
uv 的 ``pip`` 子命令没有 ``download``，离线 ZIP 无 uv 等价物。
"""

import argparse
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
ROOT = SCRIPT_DIR.parent
OUTPUT_DIR = SCRIPT_DIR / "output" / "wheels"
PYPROJECT = ROOT / "pyproject.toml"

# 内容断言的期望值（唯一真身在计划文档：`.claude/plan/PLAN.md` §2.2 / §2.4）-------

EXPECTED_SCRIPTS = {
    "dolphin-config": "dolphin_config.cli.main:main",
    "dolphin-backup-workflows": "dolphin_config.cli.backup_workflows:main",
    "dolphin-delete-task-no-wf": "dolphin_config.cli.delete_task_no_wf:main",
    "dolphin-clean-task-dup-deps": "dolphin_config.cli.clean_task_dup_deps:main",
    "dolphin-user-auth": "dolphin_config.cli.user_auth:main",
    "dolphin-sync-resources": "dolphin_config.cli.sync_resources:main",
    "dolphin-export-maps": "dolphin_config.cli.export_maps:main",
}

EXPECTED_TEMPLATES = {
    "dolphin_config/config/template/workflow.json",
    "dolphin_config/config/template/task-SQL.json",
    "dolphin_config/config/template/task-SHELL.json",
    "dolphin_config/config/template/task-PYTHON.json",
    "dolphin_config/config/template/task-SEATUNNEL.json",
    "dolphin_config/config/template/task-DEPENDENT.json",
}

# 运行期数据目录：只能落在工作目录，绝不能随包分发（硬约束 C1 / C3）
FORBIDDEN_PREFIXES = ("config/cache/", "logs/", "output/")


def _run(cmd, cwd):
    print("  $ {}".format(" ".join(map(str, cmd))))
    subprocess.check_call(cmd, cwd=str(cwd))


def _require_uv():
    """取 uv 可执行文件路径；不在 PATH 上就报错给指引（**不回落 pip**，理由见模块 docstring）。"""
    uv = shutil.which("uv")
    if uv is None:
        raise SystemExit(
            "未找到 uv：自 S23 起本项目以 uv 为唯一构建工具链，不回落 pip。\n"
            "  安装：winget install --id astral-sh.uv，或 python -m pip install uv\n"
            "  装好后确认 `uv --version` 可用，再重跑本脚本。"
        )
    return uv


def _download_deps(wheelhouse_dir, main_wheel):
    """把主包依赖的 wheel 拉进 wheelhouse（**本脚本唯一保留 pip 的步骤**）。

    为什么还用 pip：uv 的 ``pip`` 子命令只有 compile / sync / install / uninstall / freeze /
    list / show / tree / check，**没有 ``download``**；离线 ZIP 要的是「只取 wheel、不安装」，
    uv 没有等价能力（``install --target`` 是解包安装，不是 wheel 包）。
    这是**声明例外**：登记在 ``.claude/plan/status.md`` §3.5 第 29 条，判据 C12 允许此处命中。
    """
    _run(
        [
            sys.executable,
            "-m",
            "pip",
            "download",
            "--only-binary=:all:",
            "--dest",
            str(wheelhouse_dir),
            str(main_wheel),
        ],
        cwd=ROOT,
    )


def _read_pyproject(pattern):
    match = re.search(pattern, PYPROJECT.read_text(encoding="utf-8"), re.MULTILINE)
    if not match:
        raise SystemExit(f"无法从 {PYPROJECT} 解析: {pattern}")
    return match.group(1)


def _bump_version(new_version):
    old_version = _read_pyproject(r'^version\s*=\s*"([^"]+)"')
    if new_version and new_version != old_version:
        content = PYPROJECT.read_text(encoding="utf-8")
        PYPROJECT.write_text(
            re.sub(r'^(version\s*=\s*)"[^"]+"', rf'\1"{new_version}"', content, flags=re.MULTILINE),
            encoding="utf-8",
            newline="",
        )
        print(f"版本升级: {old_version} → {new_version}")
        return new_version
    print(f"当前版本: {old_version} (未变更)")
    return old_version


def _clean_artifacts():
    """清掉构建在仓库根留下的中间物（对齐参考项目的收尾动作）。"""
    for name in ("build", "dist"):
        shutil.rmtree(ROOT / name, ignore_errors=True)
    for egg_info in ROOT.glob("*.egg-info"):
        shutil.rmtree(egg_info, ignore_errors=True)


def _parse_console_scripts(text):
    """从 ``entry_points.txt`` 取 ``[console_scripts]`` 段，返回 ``{命令: 目标}``。"""
    scripts = {}
    section = None
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].strip()
            continue
        if section == "console_scripts" and "=" in line:
            key, _, value = line.partition("=")
            scripts[key.strip()] = value.strip()
    return scripts


# 内容级断言（硬约束 C7）：包内不得出现真实凭证与内网标识。
# ⚠️ 这里只放「关键字」与「形态」，**不放任何具体凭证值本身** ——
# 否则这个断言脚本自己就成了泄密点（硬约束 C6）。
# 「疑似 token」用十六进制串形态兜底：将来谁把 token 写回包内都会被构建期挡下。
FORBIDDEN_TEXT_PATTERNS = (
    (re.compile(r"hengrui", re.IGNORECASE), "内网域名关键字"),
    (re.compile(r"_GitRoot"), "机器/个人专属路径"),
    (re.compile(r"(?<![0-9a-fA-F])[0-9a-fA-F]{32,}(?![0-9a-fA-F])"), "疑似凭证（32 位以上十六进制串）"),
    # 前边界用 (?<![A-Za-z0-9]) 而不是 \b：``DEFAULT_USER_PASSWORD = "xxx"`` 里 `_` 也算词字符，
    # 用 \b 会漏掉这种最常见的内置默认密码写法（实测漏网后才改成这样）。
    # 键名后允许跟一个引号 → 覆盖 JSON / dict 写法 ``"default_user_password": "xxx"``。
    (re.compile(r"""(?i)(?<![A-Za-z0-9])(?:password|passwd|pwd)["']?\s*[:=]\s*["'][^"'\n]{4,}["']"""), "硬编码密码"),
)

# 「疑似凭证」只扫包内自己的源码/数据；dist-info 的 RECORD 是构建期生成的 base64 摘要，排除以免误报
HEX_SCAN_PREFIX = "dolphin_config/"

TEXT_SUFFIXES = (".py", ".json", ".txt", ".md", ".toml", ".cfg", ".ini", ".yaml", ".yml")


def _is_text_entry(entry):
    """判断 wheel 条目是否为可读文本（只对文本做内容级断言）。"""
    return entry.endswith(TEXT_SUFFIXES) or entry.rsplit("/", 1)[-1] in ("WHEEL", "说明")


def _check_wheel(wheel_path, name):
    """校验 wheel 内容，返回 ``(problem 列表, 摘要字典)``；problems 为空即合规（硬约束 C3 / C7）。"""
    dist_prefix = name.replace("-", "_") + "-"
    problems = []
    actual_scripts = {}
    text_entries = 0

    with zipfile.ZipFile(wheel_path) as zf:
        entries = [info.filename for info in zf.infolist() if not info.is_dir()]

        # ① 命名空间：只允许自家包目录与自家 dist-info —— 顶层 api/ config/ utils/ 回潮即失败
        stray = sorted(e for e in entries if not e.startswith(("dolphin_config/", dist_prefix)))
        if stray:
            problems.append(f"出现目标命名空间与 dist-info 之外的条目: {stray}")

        # ② 包内模板必须随包分发（缺了它，装完 get_template 会静默返回 {}）
        missing = sorted(EXPECTED_TEMPLATES - set(entries))
        if missing:
            problems.append(f"缺少包内模板: {missing}")

        # ③ 运行期数据与字节码绝不能入包
        for entry in entries:
            if entry.startswith(FORBIDDEN_PREFIXES):
                problems.append(f"混入运行期数据: {entry}")
            elif entry.endswith(".pyc") or "__pycache__" in entry:
                problems.append(f"混入字节码: {entry}")

        # ④ 命令入口齐全且指向正确
        entry_points_name = next((e for e in entries if e.endswith(".dist-info/entry_points.txt")), None)
        if entry_points_name is None:
            problems.append("wheel 内没有 entry_points.txt（缺少 [project.scripts]？）")
        else:
            actual_scripts = _parse_console_scripts(zf.read(entry_points_name).decode("utf-8"))
            if actual_scripts != EXPECTED_SCRIPTS:
                problems.append(f"console_scripts 不符 —— 实际: {actual_scripts}；期望: {EXPECTED_SCRIPTS}")

        # ⑤ 内容级：包内不得出现真实凭证与内网标识（硬约束 C7）
        for entry in entries:
            if not _is_text_entry(entry):
                continue
            text_entries += 1
            text = zf.read(entry).decode("utf-8", errors="replace")
            for pattern, reason in FORBIDDEN_TEXT_PATTERNS:
                if reason.startswith("疑似凭证") and not entry.startswith(HEX_SCAN_PREFIX):
                    continue
                hit = pattern.search(text)
                if hit:
                    problems.append(f"{reason}: {entry} 命中 {hit.group(0)!r}")

    summary = {
        "entries": len(entries),
        "templates": len(EXPECTED_TEMPLATES & set(entries)),
        "scripts": len(actual_scripts),
        "text_entries": text_entries,
    }
    return problems, summary


def main(argv=None):
    parser = argparse.ArgumentParser(description="构建 dolphin-config wheel（含内容断言，可选离线 ZIP）")
    parser.add_argument("version", nargs="?", help="新版本号，省略则沿用 pyproject.toml 里的")
    parser.add_argument("--with-deps", action="store_true", help="把运行依赖 wheel 一起打进 ZIP")
    args = parser.parse_args(argv)

    name = _read_pyproject(r'^name\s*=\s*"([^"]+)"')
    uv = _require_uv()
    version = _bump_version(args.version)
    wheelhouse_dir = OUTPUT_DIR / "wheelhouse" / f"{name}-{version}"

    try:
        _clean_artifacts()
        wheelhouse_dir.mkdir(parents=True, exist_ok=True)

        # 1. 主包 wheel（构建工具链 = uv；依赖由 --with-deps 单独处理）
        _run([uv, "build", "--wheel", "--out-dir", str(wheelhouse_dir)], cwd=ROOT)

        # 2. 收集主包 wheel（wheel 文件名里的 `-` 会被归一化成 `_`）
        wheel_prefix = name.replace("-", "_") + "-"
        main_wheels = sorted(
            path
            for path in wheelhouse_dir.iterdir()
            if path.name.startswith(wheel_prefix) and path.name.endswith(".whl")
        )
        if len(main_wheels) != 1:
            raise SystemExit(f"主包 wheel 数量异常（期望 1 个）: {[p.name for p in main_wheels]}")
        main_wheel = main_wheels[0]
        print(f"\n主包 wheel: {main_wheel}")

        # 3. 内容断言 —— 不绿即失败，构建物不可用（硬约束 C3）
        problems, summary = _check_wheel(main_wheel, name)
        print(f"  条目总数: {summary['entries']}")
        print(f"  包内模板: {summary['templates']}/{len(EXPECTED_TEMPLATES)}")
        print(f"  命令入口: {summary['scripts']}/{len(EXPECTED_SCRIPTS)}")
        print(f"  内容级扫描: {summary['text_entries']} 个文本条目（禁真实 token / 内网标识）")
        if problems:
            for problem in problems:
                print(f"  [失败] {problem}")
            raise SystemExit("wheel 内容断言失败")
        print("  内容断言: 全部通过")

        # 4. 可选：拉依赖并打离线 ZIP（依赖为当前平台的 wheel，见模块 docstring）
        if args.with_deps:
            _download_deps(wheelhouse_dir, main_wheel)
            zip_path = OUTPUT_DIR / f"{name}-{version}-offline.zip"
            with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
                for path in sorted(wheelhouse_dir.iterdir()):
                    zf.write(path, arcname=path.name)
            print(f"\n离线 ZIP: {zip_path}")
    finally:
        _clean_artifacts()


if __name__ == "__main__":
    raise SystemExit(main())
