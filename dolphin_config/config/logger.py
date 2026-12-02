"""日志：控制台 + 单个文件 handler，配置在**最晚可能的时刻**生效。

三条设计取舍（都与「路径来自运行根 base」这条约束直接相关）：

1. **handler 只挂在包级 logger `dolphin_config` 上**（既不挂每个模块，也不挂 root）：
   - 挂每个模块 → 改前缀时要遍历 `loggerDict` 重建 handler（旧实现，脆且慢）；
   - 挂 root → 第三方库（urllib3 / requests）的记录会一起写进我们的日志文件（噪声外溢）；
   - 挂包级 → 本包模块都是它的子节点（自动继承 handler 与级别），第三方不是。
2. **级别与目录都在 `configure_logging()` 里定**，而它由 CLI 在 `parse_args()` **之后**调用 ——
   import 期就取会漏掉 `--data-dir`（见 `config/paths.py` 的三层解析）。
3. **不调用 `configure_logging()` 就不落盘**：`get_logger()` 只返回 logger 对象、不做任何 I/O ——
   这既是约束 C11「不在 import 期落盘」的落点，也是旧实现「跑 `--help` 也会建日志目录」的根因。
"""

import logging
import sys
from datetime import datetime

from dolphin_config.config.settings import get_path, get_setting

#: handler 的宿主 logger —— 见模块 docstring 第 1 条
PACKAGE_LOGGER_NAME = "dolphin_config"

# 日志级别映射
LOG_LEVELS = {
    "DEBUG": logging.DEBUG,
    "INFO": logging.INFO,
    "WARNING": logging.WARNING,
    "ERROR": logging.ERROR,
    "CRITICAL": logging.CRITICAL,
}

# 两个格式化器：控制台给人看（时间 + 级别），文件里多带 logger 名（定位用）
CONSOLE_FORMAT = "%(asctime)s %(levelname)-7s %(message)s"
FILE_FORMAT = "%(asctime)s %(name)-14s %(levelname)-7s %(message)s"

# 本模块创建的 handler（按**身份**持有 → 重新配置时不必遍历 loggerDict 去找它们）
_console_handler = None
_file_handler = None

#: 「**调用栈补充记录**」的标记键：`logger.error(..., extra={STACK_ATTR: True})`。
#: 目的是给同一个错误做**分流** —— 控制台只给人看一句「哪儿错了」，完整调用栈留给排查：
#:   * 有日志文件（带了 `-e`）：栈只进文件，控制台不重复喷；
#:   * 没有日志文件：栈照常在控制台输出 —— 否则就是**把错误吞了**。
#: 与 `print_sensitive`（只进控制台、不落文件）正好是一对反向需求。
#: 当前唯一使用者是 `cli/main.py` 的顶层兜底异常处理。
STACK_ATTR = "stack_trace"


class _ConsoleStackFilter(logging.Filter):
    """控制台 handler 专用过滤器：栈补充记录**只在没有日志文件可落时**才输出。

    注意只挂控制台 —— 文件 handler **不加**此过滤器，否则有文件时栈就两处都看不到了。
    """

    def filter(self, record: logging.LogRecord) -> bool:
        if not getattr(record, STACK_ATTR, False):
            return True
        return not file_logging_enabled()


def _build_console_handler() -> logging.StreamHandler:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(logging.Formatter(fmt=CONSOLE_FORMAT, datefmt="%H:%M:%S"))
    handler.addFilter(_ConsoleStackFilter())
    return handler


def _build_file_handler(prefix: str) -> logging.FileHandler:
    """建文件 handler；日志目录在这里**才**创建（不在 import 期，见模块 docstring 第 3 条）。"""
    log_dir = get_path("logs_dir")
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / f"{prefix}-{datetime.now().strftime('%Y-%m-%d')}.log"
    handler = logging.FileHandler(log_file, encoding="utf-8-sig", delay=True)
    handler.setFormatter(logging.Formatter(fmt=FILE_FORMAT, datefmt="%Y-%m-%d %H:%M:%S"))
    return handler


def configure_logging(prefix: str = None) -> None:
    """配置**包级 logger** 的 handler 与级别（幂等，可重复调用）。

    Args:
        prefix: 日志文件前缀（一般传环境名）；**为空则整场不写文件** ——
            保持旧语义「没指定环境就没有日志文件」，也避免只读命令凭空造日志目录。

    级别每次调用都从配置重读，因此 `--data-dir` 换到另一个 base 后级别也跟着换。
    """
    global _console_handler, _file_handler

    logger = logging.getLogger(PACKAGE_LOGGER_NAME)
    log_level = str(get_setting("log_level") or "INFO").upper()
    logger.setLevel(LOG_LEVELS.get(log_level, logging.INFO))

    if _console_handler is None:
        _console_handler = _build_console_handler()
    if _console_handler not in logger.handlers:
        logger.addHandler(_console_handler)

    # 文件 handler 整只重建：不做「原地改文件名」——旧实现的遍历重建就是从这里长出来的
    if _file_handler is not None:
        logger.removeHandler(_file_handler)
        _file_handler.close()
        _file_handler = None
    if prefix:
        _file_handler = _build_file_handler(str(prefix))
        logger.addHandler(_file_handler)


def file_logging_enabled() -> bool:
    """当前是否有文件 handler 生效（= 是否用**非空** prefix 调过 `configure_logging`）。

    给 `_ConsoleStackFilter` 判断「栈有没有别处可落」用：没有日志文件时，
    栈补充记录必须留在控制台，否则就是**把错误吞掉**。
    """
    return _file_handler is not None


def get_logger(name: str = __name__) -> logging.Logger:
    """取日志器（**不挂 handler、不设级别**：两者都由 `configure_logging()` 统一决定）。

    刻意不做任何 I/O：本函数在 import 期就会被各模块调用（`logger = get_logger(__name__)`），
    一旦在这里建目录或挂文件 handler，就违反约束 C11（不在 import 期落盘），
    而且此时 CLI 还没解析 `--data-dir`（跑 `--help` 也会创建日志目录）。

    ⚠️ `__name__ == "__main__"` 时归到**包级 logger**：`python -m dolphin_config.cli.<模块>`
    会把该模块当脚本执行，此时 `__name__` 就是 `"__main__"`；照原样用会得到一个**孤立的
    `__main__` logger** —— 它既不在包级节点之下（不继承 handler），也进不了日志文件。
    （handler 现在只挂包级节点，所以这个「名字问题」会真的丢日志；旧实现因为在每个 logger
    上各挂一套才侥幸掩盖了它。实测于 S17，见 `.claude/plan/stages.md` §9.23 ①。）
    """
    if name == "__main__":
        name = PACKAGE_LOGGER_NAME
    return logging.getLogger(name)


def print_sensitive(message: str) -> None:
    """敏感信息专用输出：**只打控制台，不写日志文件**。

    走 print 而不是 logger —— 日志可能已挂 FileHandler（`logs/*.log`），
    新建用户的初始密码要给人看，但不该落进日志文件。
    """
    print(message, flush=True)
