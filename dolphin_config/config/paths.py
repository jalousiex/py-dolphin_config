"""运行根（base）解析 —— 全项目「路径」的唯一来源。

运行资产（配置 / 日志 / 模板 / 产出）全部挂在**唯一运行根 base** 下（硬约束 C11）。
base 只允许三层优先级（低 → 高）::

    <home>/.dolphin-scheduler          ← 默认：新用户开箱即用
      ← <CWD>/dolphin.json 存在         ← 工作区模式：base 钉到 <CWD>/.dolphin（或由指针里的 data_dir 指定）
      ← --data-dir <路径>               ← 临时覆盖，最高

三条设计约束（写下来免得后人反悔）：

1. **本模块只依赖标准库**：不导入包内其它模块，**也不读 `settings.json`** ——
   `settings.json` 的位置本身由 base 决定，反过来读配置就会成环
   （与 `logger ↔ config` 属同一类问题，S12 已经吃过一次）。
2. **不在 import 期建目录**：目录由使用方在真正要写时创建 ——
   否则 `--help`、纯打印这类只读路径也会凭空造目录（约束 C8）。
3. **文件坏掉就抛错，不静默降级**：与工作区配置同一口径（见 `status.md` §3.5 第 16 条）。
"""

import functools
import json
import sys
from pathlib import Path

#: 用户级运行根目录名（新用户默认）
USER_DIR_NAME = ".dolphin-scheduler"

#: 工作区指针文件名 —— 放在**工作目录**下，存在即进入「工作区模式」
POINTER_FILE_NAME = "dolphin.json"

#: 工作区模式下的默认运行根（相对工作目录）。收进点目录，不污染仓库根。
WORKSPACE_DIR_NAME = ".dolphin"

#: 目录配置项 → base 下的默认子目录名（**布局与覆盖键的唯一真身**）。
#: ``settings.json`` 的 ``paths`` 段用**同一批键**覆盖（如 ``{"paths": {"logs_dir": "mylogs"}}``）；
#: 键名与 ``get_path()`` 的入参严格一致 —— 早先两套名字（``cache`` vs ``cache_dir``）对不上，
#: 导致覆盖永远读不到，实测暴露后统一。
#: ``cache_dir`` 已于 S31 删除（三张映射表不再落盘、运行根下不再有 ``cache/``）；
#: 旧配置里残留的 ``paths.cache_dir`` 会被**静默忽略**（不报错、不生效）。
SUBDIRS = {
    "logs_dir": "logs",
    "template_dir": "template",
    "output_dir": "output",
}

#: 指针文件允许的键
_POINTER_KEYS = ("data_dir",)

# 由 CLI 注入的覆盖值（--data-dir）；None = 未指定
_override = None


def pointer_path() -> Path:
    """工作区指针文件的绝对路径（固定在工作目录下，与 base 无关）。"""
    return (Path.cwd() / POINTER_FILE_NAME).resolve()


def user_base() -> Path:
    """用户级默认运行根（绝对路径）。"""
    return (Path.home() / USER_DIR_NAME).resolve()


def is_workspace_mode() -> bool:
    """当前是否工作区模式（工作目录下存在指针文件）。"""
    return pointer_path().is_file()


def set_data_dir(path=None) -> None:
    """由 CLI 在解析完参数后注入 ``--data-dir``（None / 空串 = 清除覆盖）。

    CLI 参数解析晚于 import，所以覆盖必须在解析后显式注入 —— 这也是
    「base 不能是 import 期常量」的原因。
    """
    global _override
    _override = str(path) if path else None
    resolve_base.cache_clear()


def _read_pointer(path: Path) -> Path:
    """读工作区指针：缺 ``data_dir`` 用 ``<CWD>/.dolphin``；相对路径按指针所在目录解析。"""
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception as e:
        raise ValueError(f"工作区指针文件解析失败：{path}\n{e}") from e
    if not isinstance(data, dict):
        raise ValueError(f"工作区指针文件顶层应为 JSON 对象：{path}")

    unknown = sorted(key for key in data if key not in _POINTER_KEYS)
    if unknown:
        # 不用 logger：本模块不依赖包内模块（见模块 docstring 第 1 条）
        print(f"[警告] 工作区指针里存在未知键，已忽略：{unknown}（文件：{path}）", file=sys.stderr)

    raw = data.get("data_dir")
    if not raw:
        return (path.parent / WORKSPACE_DIR_NAME).resolve()
    target = Path(str(raw)).expanduser()
    return target.resolve() if target.is_absolute() else (path.parent / target).resolve()


@functools.lru_cache(maxsize=1)
def resolve_base() -> Path:
    """解析运行根 base（绝对路径）。优先级：``--data-dir`` > 工作区指针 > 用户目录。"""
    if _override:
        return Path(_override).expanduser().resolve()
    ptr = pointer_path()
    if ptr.is_file():
        return _read_pointer(ptr)
    return user_base()


def settings_file() -> Path:
    """工作区配置文件的绝对路径（``<base>/settings.json``）。"""
    return resolve_base() / "settings.json"


def describe() -> str:
    """一行说明当前 base 与它的来源 —— 用于报错指引与排障。"""
    if _override:
        source = "--data-dir"
    elif is_workspace_mode():
        source = f"工作区指针 {POINTER_FILE_NAME}"
    else:
        source = "用户目录默认"
    return f"{resolve_base()}（来源：{source}）"
