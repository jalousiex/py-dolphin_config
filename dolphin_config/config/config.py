import copy
import json
import os

from dolphin_config.config.logger import get_logger
from dolphin_config.config.settings import get_setting

logger = get_logger(__name__)

# 配置
# 三张平台映射表（datasource_map / environment_map / user_map）自 S31 起**不再落盘**：
# 它们由 DolphinSchedulerAPI 按需实时查询、只缓存在实例内存里（见 api/dolphin_api.py 的 MAP_KEYS）。
# 需要人工留存时用 `dolphin-export-maps` 导出到运行根 output/，本模块不参与映射的读写。
DEFAULT_ENV = "dev"

# ── 可配置项 ──────────────────────────────────────────────────────────────────
# 分层：模块级默认值（settings.py 的 SETTINGS_DEFAULTS）→ 工作区配置 <base>/settings.json。
# 键表与优先级见 .claude/plan/stages.md §9.15；环境变量只用于**凭证与平台地址**（见下方
# _build_dolphin_env_config），日志级别等普通配置**只认配置**。
# 普通配置项一律由消费方**直接** settings.get_setting(key) 读取。

# 以下参数覆盖template.py中定义的参数
# 默认工作流参数配置
DEFAULT_WORKFLOW_PARAMS = {
    "description": "runtype：F全量，I使用默认增量，未配置增量的仍然全量 dt：取调度日期 mn：增量范围",
    "globalParams": [
        {"prop": "dt", "value": "${system.biz.curdate}", "direct": "IN", "type": "VARCHAR"},
        {"prop": "runtype", "value": "I", "direct": "IN", "type": "VARCHAR"},
        {"prop": "mn", "value": "-3", "direct": "IN", "type": "VARCHAR"},
    ],
    "executionType": "SERIAL_PRIORITY",  # PARALLEL, SERIAL_WAIT, SERIAL_DISCARD, SERIAL_PRIORITY
}

# 默认任务参数配置
DEFAULT_TASK_PARAMS = {
    "SEATUNNEL": {
        "workerGroup": "seatunnel",
        "environmentCode": "${api.get_map_code('environment_map', 'seatunnel')}",
        "taskParams": {
            "deployMode": "cluster",
            "rawScript": "@code/scheduler/${project.name}/${workflow.name}/${name}.conf",
        },
    },
    "SHELL": {
        "taskParams": {
            "rawScript": "@code/scheduler/${project.name}/${workflow.name}/${name}.sh",
        },
    },
    "PYTHON": {
        "workerGroup": "seatunnel",
        "environmentCode": "${api.get_map_code('environment_map', 'python')}",
        "taskParams": {
            "rawScript": "@code/scheduler/${project.name}/${workflow.name}/${name}.py",
        },
    },
    "SQL": {
        "failRetryTimes": 1,
        "failRetryInterval": 1,
        "taskParams": {
            "sqlType": "1",
            # datasource / sql 不再内置默认值（包不含实例化内容，硬约束 C7）：
            # 由 get_task_default_params 按工作区配置 sql_datasource_map_key / sql_task_path 注入。
        },
    },
}


def get_task_default_params(task_type):
    """取任务类型的默认参数；SQL 的数据源与脚本路径按工作区配置注入（硬约束 C10 分层）。

    读取的是 settings 两层（模块默认值 → settings.json），在合并期（运行时）取值，
    不在 import 期触发校验（硬约束 C8）。留空的键不注入 —— 缺配置由执行路径
    （Task.process）报错给指引，纯打印路径不受影响。
    """
    defaults = copy.deepcopy(DEFAULT_TASK_PARAMS.get(task_type, {}))
    if task_type == "SQL":
        map_key = get_setting("sql_datasource_map_key")
        if map_key:
            defaults.setdefault("taskParams", {})
            defaults["taskParams"]["datasource"] = (
                "${api.get_map_code('datasource_map', '%s')}" % map_key
            )
        sql_path = get_setting("sql_task_path")
        if sql_path:
            defaults.setdefault("taskParams", {})
            defaults["taskParams"]["sql"] = sql_path
    return defaults


# Dolphin 环境配置**骨架**（不含动态加载的 project_map 和 datasource_map）
#
# ⚠️ 这里只保留「环境名 → 配置项」的结构，**值一律留空**（硬约束 C7：包内不得含实例化内容，
#    不得出现真实凭证与平台地址）。实际值全部由环境变量注入，见下方 _build_dolphin_env_config：
#      DW_dolphin_url_{ENV} / DW_dolphin_url_LIST / DW_dolphin_token_{ENV} / DW_dolphin_token_LIST
#    留空不会在 import 期报错；只有真的要用某个环境时（get_dolphin_env）才报错给指引（硬约束 C8）。
_DOLPHIN_ENV_SKELETON = {
    "dev": {"api_url": "", "token": ""},
    "tst": {"api_url": "", "token": ""},
    "uat": {"api_url": "", "token": ""},
    "prod": {"api_url": "", "token": ""},
}


def _parse_multi_tokens(raw: str) -> dict:
    """
    支持两种格式
      - JSON 字符串         {"dev": "token1", "prod": "token2"}
      - 分号分隔的键值对    dev=token1;prod=token2
    """
    try:
        data = json.loads(raw)
        if isinstance(data, dict):
            return {k: str(v) for k, v in data.items()}
    except Exception:
        pass

    result = {}
    for part in raw.split(";"):
        if not part.strip():
            continue
        if "=" in part:
            k, v = part.split("=", 1)
            result[k.strip()] = v.strip()
    return result


def _build_dolphin_env_config():
    """
    构建最终 DOLPHIN_ENV_CONFIG —— 值**全部**来自环境变量（包内不保留任何默认凭证与地址）：
      1. token：先取 DW_dolphin_token_LIST 的映射 {"dev": "token1", ...} 或 dev=token1;prod=token2，
               未命中再取 DW_dolphin_token_{ENV}，最后**仅 prod** 回退裸 DW_dolphin_token
      2. api_url：先取 DW_dolphin_url_LIST 的映射，未命中再取 DW_dolphin_url_{ENV}，
                  最后**仅 prod**回退裸 DW_dolphin_url
    两项都可能为空；为空不在此处报错（import 期无副作用），由 get_dolphin_env 在真正用到时报错给指引。
    """
    token_overrides = {}
    url_overrides = {}
    for variable_name, overrides in (
        ("DW_dolphin_token_LIST", token_overrides),
        ("DW_dolphin_url_LIST", url_overrides),
    ):
        raw_multi = os.getenv(variable_name)
        if not raw_multi:
            continue
        try:
            overrides.update(_parse_multi_tokens(raw_multi))
        except Exception as e:
            logger.warning(f"解析环境变量失败 {variable_name}: {e}")

    cfg = {}
    for env in _DOLPHIN_ENV_SKELETON:
        # token 三级：LIST 映射 → DW_dolphin_token_{ENV} → 裸 DW_dolphin_token（仅 prod）
        token = (
            token_overrides.get(env)
            or os.getenv(f"DW_dolphin_token_{env.upper()}")
            or _bare_token_for(env)
        )
        # URL 三级：LIST 映射 → DW_dolphin_url_{ENV} → 裸 DW_dolphin_url（仅 prod）
        api_url = (
            url_overrides.get(env)
            or os.getenv(f"DW_dolphin_url_{env.upper()}")
            or (os.getenv("DW_dolphin_url") if env == "prod" else "")
            or ""
        )
        cfg[env] = {"api_url": api_url, "token": token}
    return cfg


def _bare_token_for(env):
    """裸 `DW_dolphin_token` 兜底 —— **只对 prod 生效**。

    历史环境里该变量存的是单环境（生产）token；非 prod 环境读它，等于把生产凭证当测试环境配置用。
    故仅 prod 回退，口径与 `dwtools.resolve_env_var` 一致。
    """
    if env != "prod":
        return ""
    return os.getenv("DW_dolphin_token") or ""


def _missing_env_config_hint(env: str, missing: list) -> str:
    """拼出「缺配置」的修复指引（不交互、不落盘，只报错，硬约束 C8）。"""
    upper = env.upper()
    return (
        f"环境 {env} 的配置不完整，缺少: {'、'.join(missing)}\n"
        "本包不内置任何凭证与平台地址（包内不含实例化内容），请用环境变量注入后重试：\n"
        f"  DW_dolphin_url_{upper}=https://<调度平台主机>/dolphinscheduler\n"
        f"  DW_dolphin_token_{upper}=<平台生成的 token>\n"
        "\n"
        "也可以用 *_LIST 一次注入多个环境的 URL 或 token（JSON 对象或分号键值对）：\n"
        '  DW_dolphin_url_LIST={"dev":"https://dev.example/dolphinscheduler"}\n'
        '  DW_dolphin_token_LIST={"dev":"xxx","tst":"yyy"}\n'
        "  DW_dolphin_url_LIST=dev=https://dev.example/dolphinscheduler;tst=https://tst.example/dolphinscheduler\n"
        "  DW_dolphin_token_LIST=dev=xxx;tst=yyy\n"
        "\n"
        "PowerShell 示例：\n"
        f"  $env:DW_dolphin_url_{upper} = 'https://...'\n"
        f"  $env:DW_dolphin_token_{upper}   = '...'\n"
        "\n"
        "完整说明见 README 的「环境变量」一节。"
    )


def get_dolphin_env(env="dev"):
    """获取指定环境的 Dolphin 配置, env 为空时默认 dev。

    缺配置时抛 ValueError（带修复指引，不交互、不落盘）；调用方只有 DolphinSchedulerAPI.from_env，
    所以纯打印路径（如 `dolphin-config -r git_example`）不会触发本校验。
    """
    if env not in DOLPHIN_ENV_CONFIG:
        raise KeyError(f"未找到指定环境配置: {env}")
    conf = DOLPHIN_ENV_CONFIG[env].copy()
    missing = [key for key in ("api_url", "token") if not conf.get(key)]
    if missing:
        raise ValueError(_missing_env_config_hint(env, missing))
    return conf


# 最终对外的 DOLPHIN_ENV_CONFIG（已应用环境变量覆盖）
DOLPHIN_ENV_CONFIG = _build_dolphin_env_config()
