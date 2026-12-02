#!/usr/bin/env python
"""
海豚调度配置工具主程序
"""

import argparse
import logging
from collections import Counter
from pathlib import Path

from dolphin_config.api.dolphin_api import DolphinSchedulerAPI
from dolphin_config.cli import add_data_dir_argument
from dolphin_config.config import paths
from dolphin_config.config.logger import STACK_ATTR, configure_logging, get_logger
from dolphin_config.config.settings import get_setting, settings_path
from dolphin_config.config.yaml_handler import find_latest_version_dir, load_project_tree

logger = get_logger(__name__)

DATE_DIR_PATTERN = r"\d{8}(?:-\d)?"


class ExecutionSummaryHandler(logging.Handler):
    """收集本次执行的告警和错误日志，用于流程结束时汇总。"""

    def __init__(self):
        super().__init__(level=logging.WARNING)
        self.messages = {"警告": [], "错误": []}

    def emit(self, record):
        # 「调用栈补充记录」不计入汇总：同一件事已经在上面报过一条错误了，
        # 汇总里再来一条，看起来就像出了两个错。
        if getattr(record, STACK_ATTR, False):
            return
        category = "错误" if record.levelno >= logging.ERROR else "警告"
        # 明细只取**首行**：多行的原因说明（如缺环境变量的修复指引）上方已经完整打印过，
        # 汇总里再铺一遍会把收尾的执行框冲散。
        first_line, _, rest = record.getMessage().partition("\n")
        self.messages[category].append(first_line + ("…" if rest else ""))


def log_exception_stack(exc: BaseException):
    """把异常的**完整调用栈**单独发一条记录（带 `STACK_ATTR` 标记），不混进上面那行错误里。

    为什么不直接 `logger.error(..., exc_info=True)`：那样栈会紧跟错误文案一起喷到控制台，
    对使用者是噪声 —— 真正要看的往往只是「错误原因」（如缺哪个环境变量）。
    打上标记后由 `config/logger.py` 的 `_ConsoleStackFilter` 分流：
    **有日志文件（带了 `-e`）→ 栈只进文件**；没有文件可落 → 栈照常在控制台输出，不会丢。
    """
    logger.error("异常调用栈：", exc_info=exc, extra={STACK_ATTR: True})


def log_execution_summary(summary_handler: ExecutionSummaryHandler):
    """输出整体执行状态及告警、错误摘要。"""
    warnings = Counter(summary_handler.messages["警告"])
    errors = Counter(summary_handler.messages["错误"])
    if errors:
        status = "失败"
    elif warnings:
        status = "完成（有警告）"
    else:
        status = "成功"

    logger.info(f"│ 执行汇总: {status}，警告 {sum(warnings.values())} 条，错误 {sum(errors.values())} 条")
    for category, messages in (("警告", warnings), ("错误", errors)):
        for message, count in messages.items():
            suffix = f"（{count} 次）" if count > 1 else ""
            logger.info(f"│ {category}: {message}{suffix}")


def find_file_by_suffixs(
    base_dir: Path, suffixs: list[str], recursive: bool = False, ignore_dirs: list[str] = None
) -> list[Path]:
    """
    在指定目录下查找特定后缀的文件列表，支持递归和忽略特定目录。
    """
    base_dir = Path(base_dir).resolve()
    if not base_dir.exists():
        return []
    if base_dir.is_file():
        return [base_dir] if base_dir.suffix.lstrip(".") in suffixs else []
    if ignore_dirs is None:
        ignore_dirs = []
    matched_files = []
    for item in base_dir.iterdir():
        if item.is_dir():
            if recursive and item.name not in ignore_dirs:
                matched_files.extend(find_file_by_suffixs(item, suffixs, recursive, ignore_dirs))
        elif item.suffix.lstrip(".") in suffixs:
            matched_files.append(item)
    return matched_files


def main():
    """
    主流程入口：查找最新版本目录，批量处理调度任务。
    """
    global logger
    summary_handler = ExecutionSummaryHandler()
    root_logger = logging.getLogger()
    root_logger.addHandler(summary_handler)
    parser = argparse.ArgumentParser(description="更新 Dolphin 任务")
    parser.add_argument("--env", "-e", type=str, default=None, help="环境 (dev, tst, uat, prod)")
    parser.add_argument("--git-root", "-r", type=str, default=None, help="Git 代码路径，用于相对引用的根目录")
    parser.add_argument("--config", "-c", type=str, default=None, help="YAML 配置的路径，支持目录")
    parser.add_argument("--force-update", "-f", action="store_true", help="强制更新模式，将更新操作调整为强制操作")
    add_data_dir_argument(parser)

    args = parser.parse_args()
    paths.set_data_dir(args.data_dir)
    # 代码根目录有两个来源：-r 与工作区配置 git_root；判据必须同时看两者，
    # 否则「用配置代替 -r」时会被多打一遍用法。
    if not any([args.config, args.git_root, args.env, get_setting("git_root")]):
        parser.print_help()
        print()

    try:
        # 日志配置（级别来自配置，日志文件按环境前缀命名）；必须在 base 确定之后调用
        configure_logging(args.env)
    except Exception:
        pass
    logger.info(f"参数: {args}")

    try:
        # 代码根目录：-r 优先，其次工作区配置 git_root（机器专属路径不进包，硬约束 C7）
        git_root = args.git_root or get_setting("git_root")
        if not git_root:
            raise ValueError(
                "未指定代码根目录：请用 -r/--git-root 指定，或在工作区配置里设置 git_root 后重试。\n"
                f"配置文件：{settings_path()}\n"
                '示例内容：{"git_root": "D:/git/dw"}'
            )
        repo_root = Path(git_root).resolve()
        change_dir = get_setting("change_dir")
        output_scheduler_dir = repo_root / change_dir / "yyyymmdd" / "scheduler"
        change_scheduler_dir = None
        yaml_list = []
        scheduler_dir = None

        # 如果未指定 config, 则按以下规则查找
        if args.config:
            config_path = Path(args.config)
            if yaml_list := find_file_by_suffixs(output_scheduler_dir / config_path, ["yaml", "yml"]):
                scheduler_dir = output_scheduler_dir / config_path
            else:
                change_scheduler_dir = find_latest_version_dir(repo_root / change_dir, DATE_DIR_PATTERN) / "scheduler"
                if yaml_list := find_file_by_suffixs(change_scheduler_dir / config_path, ["yaml", "yml"]):
                    scheduler_dir = change_scheduler_dir / config_path
                elif yaml_list := find_file_by_suffixs(repo_root / config_path, ["yaml", "yml"]):
                    scheduler_dir = repo_root / config_path
                elif yaml_list := find_file_by_suffixs(config_path, ["yaml", "yml"]):
                    scheduler_dir = config_path.resolve()
                else:
                    raise ValueError(f"指定的配置文件 {args.config} 不存在")
        else:
            # 按照默认规则查找
            if yaml_list := find_file_by_suffixs(output_scheduler_dir, ["yaml", "yml"]):
                scheduler_dir = output_scheduler_dir
            else:
                change_scheduler_dir = find_latest_version_dir(repo_root / change_dir, DATE_DIR_PATTERN) / "scheduler"
                if yaml_list := find_file_by_suffixs(change_scheduler_dir, ["yaml", "yml"]):
                    scheduler_dir = change_scheduler_dir
                else:
                    raise ValueError(
                        f"未找到可处理的 YAML 配置，请检查默认目录: {output_scheduler_dir} 或 {change_scheduler_dir}"
                    )

        if scheduler_dir.is_file():
            scheduler_dir = scheduler_dir.parent

        logger.info("┌" + "─" * 96)
        logger.info(f"│ 代码根目录: {repo_root}")
        logger.info(f"│ 配置项目录:\t{scheduler_dir.relative_to(repo_root)}")
        logger.info("└" + "─" * 96)

    except Exception as e:
        logger.error(f" >>>失败<<< 配置解析报错: {str(e) or e.__class__.__name__}")
        log_exception_stack(e)
        root_logger.removeHandler(summary_handler)
        log_execution_summary(summary_handler)
        return

    try:
        if args.env:
            for yaml_file in yaml_list:
                logger.info("=" * 73)
                logger.info(f"│  待处理 {args.env} 配置:\t{yaml_file.relative_to(scheduler_dir)}")
                logger.info("=" * 73)

                # 使用指定的环境和 API
                with DolphinSchedulerAPI.from_env(env=args.env, code_dir=repo_root.as_posix()) as api:
                    projects = load_project_tree(yaml_path=yaml_file, api=api, code_dir=repo_root)
                    for project in projects:
                        project.process(force_update=args.force_update)
        else:
            logger.info(f"当前检测到的配置: {scheduler_dir}")
            for yaml_file in yaml_list:
                if not scheduler_dir.is_file():
                    logger.info(f"\t   {yaml_file.relative_to(scheduler_dir)}")

    except Exception as e:
        # 控制台只给「哪儿错了」，完整调用栈进日志文件（见 log_exception_stack）
        logger.error(f" >>>失败<<< 执行失败: {str(e) or e.__class__.__name__}")
        log_exception_stack(e)
    finally:
        root_logger.removeHandler(summary_handler)
        logger.info("┌" + "─" * 96)
        logger.info("│ 执行环境: " + (args.env if args.env else "未指定"))
        log_execution_summary(summary_handler)
        logger.info("└" + "─" * 96)


if __name__ == "__main__":
    """通过yaml配置对dolphin调度任务进行创建、更新

    参考用法: python -m dolphin_config --env dev --config git_example/变更管理/2025/20250708/scheduler/ --git-root git_example
    （等价命令: dolphin-config --env dev --config git_example/变更管理/2025/20250708/scheduler/ --git-root git_example）
    """
    main()
