"""工作区配置：模块级默认值 + **运行根**下的 ``settings.json`` 覆盖。

分层优先级（低 → 高，硬约束 C10 / C11）::

    模块级默认值（本文件 SETTINGS_DEFAULTS）
      → 工作区配置 <base>/settings.json     （可选，按顶层键覆盖；base 由 paths.py 解析）

环境变量**不参与本模块的分层**：只用于凭证与平台地址（见 `config.py`）——
`log_level` 曾经支持环境变量覆盖，已按用户要求去掉，**只认配置**（两个来源 = 两种真相）。

目录类配置（日志在哪、产出在哪……）默认落在 ``<base>/`` 下，可用 ``settings.json`` 的
``paths`` 段个别覆盖 —— 见 :func:`get_path`。

三条设计取舍（都有代价，写下来免得后人反悔）：

1. **凭证与平台地址不走这里**（硬约束 C9）：token / api_url 只从环境变量读，配置文件里不放凭证。
2. **文件缺失 = 正常**（用默认值）；**存在但 JSON 坏掉 = 立刻抛错** —— 否则会退化成
   「配置静默不生效」，而本项目已经吃过一类静默失败的亏（见 `.claude/plan/status.md` §3.5）。
3. **本模块只依赖标准库与 `paths.py`**（不含 `logger.py`）：``config.py`` 在 import 期就要
   ``get_logger()``，若 ``logger.py`` 反过来 import ``config`` 就会在 import 期读到尚未定义的常量。
   因此默认值放在这里当唯一真身，由 ``config.py`` / ``logger.py`` 单向引用。
"""

import functools
import json
import sys
from pathlib import Path

from dolphin_config.config import paths

# 模块级默认值（唯一真身）。空串表示「未配置」——用到时报错给指引，而不是给一个假值。
SETTINGS_DEFAULTS = {
    # ── 未配置就报错给指引的两项（本身不含机密，故允许留在包内做空默认）──
    "default_user_password": "",  # 创建用户时的默认初始密码（真实值只写在**工作区配置**里）
    "git_root": "",  # 代码根目录（机器专属路径不进包）
    # ── 有安全 / 布局默认值的四项 ──
    "tenant_code": "",  # 租户 code（**可选**）：留空时用 /tenants/list 自动获取，见 DolphinSchedulerAPI.tenant_code
    "user_email_domain": "@example.invalid",  # RFC 保留的不可投递域名（安全占位，不是实例值）
    "change_dir": "变更管理",  # 变更目录名（仓库目录布局约定）
    "log_level": "INFO",  # 日志级别（**只认配置**；不再读环境变量 LOG_LEVEL）
    # ── SQL 任务默认值（原包内默认已移除：包不含实例化内容，硬约束 C7）──
    "sql_datasource_map_key": "",  # SQL 任务默认数据源在 datasource_map 里的键名；留空 = SQL 任务必须显式配置
    "sql_task_path": "",  # SQL 任务默认 `@` 文件引用路径（支持 ${name} 等占位符）；留空 = SQL 任务必须显式配置
    # ── 目录覆盖（相对 base 或绝对路径；空 = 用 paths.SUBDIRS 的默认名）──
    "paths": {},
}

#: ``paths`` 段允许的键 —— 与 ``paths.SUBDIRS`` 一一对应
PATH_KEYS = tuple(paths.SUBDIRS)


def settings_path() -> Path:
    """工作区配置文件的绝对路径（``<base>/settings.json``，base 见 `paths.describe`）。"""
    return paths.settings_file()


@functools.lru_cache(maxsize=8)
def _read_settings_file(path: Path) -> dict:
    """读工作区配置；文件不存在返回 ``{}``；JSON 坏掉直接抛错（**不静默降级**）。

    缓存键是**文件路径**而不是「无参」：`--data-dir` / 工作区指针一变，base 就变了，
    以路径为键才不会把上一个 base 的配置当成当前 base 的（无参缓存会在换 base 后残留旧值）。
    """
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception as e:
        raise ValueError(f"工作区配置文件解析失败：{path}\n{e}") from e
    if not isinstance(data, dict):
        raise ValueError(f"工作区配置文件顶层应为 JSON 对象：{path}")

    unknown = sorted(key for key in data if key not in SETTINGS_DEFAULTS)
    if unknown:
        # 不用 logger：本模块刻意不依赖 logger（见模块 docstring 第 3 条）。
        # 拼错键名只警告不报错，但必须**看得见**，否则就是静默失效。
        print(f"[警告] 工作区配置里存在未知键，已忽略：{unknown}（文件：{path}）", file=sys.stderr)
    return {key: value for key, value in data.items() if key in SETTINGS_DEFAULTS}


def _workspace_settings() -> dict:
    """当前 base 下的工作区配置（按路径缓存，见 :func:`_read_settings_file`）。"""
    return _read_settings_file(settings_path())


def load_settings() -> dict:
    """最终生效的配置：模块级默认值被工作区配置**按顶层键**覆盖。

    ``None`` 与空串视为「未配置」，不参与覆盖 —— 这样工作区里把某个键留空等价于「没写」，
    缺必需项时的报错口径才唯一。
    """
    settings = dict(SETTINGS_DEFAULTS)
    for key, value in _workspace_settings().items():
        if value is not None and value != "":
            settings[key] = value
    return settings


def get_setting(key: str):
    """取单个配置项；未知键抛 ``KeyError``（避免键名拼错后静默拿到 ``None``）。"""
    settings = load_settings()
    if key not in settings:
        raise KeyError(f"未知配置项: {key}；可用项: {sorted(settings)}")
    return settings[key]


def get_path(name: str) -> Path:
    """取**目录类**配置项（``logs`` / ``template`` / ``output``）。

    默认落点 = ``<base>/<默认子目录名>``；可用 ``settings.json`` 的 ``paths`` 段覆盖，
    覆盖值支持相对 base 的相对路径与绝对路径。

    ⚠️ **本函数只算路径，不建目录** —— 建目录由使用方在真正要写时做（约束 C8）。
    """
    if name not in paths.SUBDIRS:
        raise KeyError(f"未知目录配置项: {name}；可用项: {sorted(paths.SUBDIRS)}")

    raw = (load_settings().get("paths") or {}).get(name)
    base = paths.resolve_base()
    if not raw:
        return base / paths.SUBDIRS[name]

    target = Path(str(raw)).expanduser()
    return target if target.is_absolute() else (base / target)
