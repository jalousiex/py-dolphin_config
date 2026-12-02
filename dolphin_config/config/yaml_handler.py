import copy
import json
import re
from pathlib import Path

import yaml
from dolphin_config.api.project import Project
from dolphin_config.api.task import Task
from dolphin_config.api.workflow import Workflow
from dolphin_config.config.config import DEFAULT_TASK_PARAMS, DEFAULT_WORKFLOW_PARAMS
from dolphin_config.config.logger import get_logger
from dolphin_config.config.settings import get_path
from dolphin_config.utils.dict_tools import deep_merge_dicts

logger = get_logger(__name__)

# 配置
# 模板有两个候选目录, 按顺序读: base 下的 template 目录优先(现场覆盖),
# 读不到再回退到包内模板(随 wheel 分发, 保证装完即用), 包内是唯一真身。
# 覆盖目录**惰性解析**(不是模块常量): base 可由 --data-dir 指定, 而那是 CLI 参数。
PACKAGE_TEMPLATE_DIR = Path(__file__).resolve().parent / "template"


def get_template(level, type_=None, config_dir=None):
    """
    通用模板获取函数, 注意模板为可用参数
    level: "workflow" 或 "task"
    type_: 任务类型, 如 "SQL", "SEATUNNEL", workflow 层可为 None

    读取顺序: config_dir(默认取 base 下的 template 目录) → 包内 template。
    逐个候选尝试、先命中先返回; 全部失败时返回 {} (沿用原静默语义)。
    """
    if level == "workflow":
        filename = "workflow.json"
    elif level == "task" and type_:
        filename = f"task-{type_.upper()}.json"
    else:
        return {}
    candidates = [Path(config_dir) if config_dir else get_path("template_dir"), PACKAGE_TEMPLATE_DIR]
    for base_dir in candidates:
        try:
            with open(base_dir / filename, "r", encoding="utf-8-sig") as f:
                return json.load(f)
        except Exception:
            continue
    return {}


def merge_with_template(yaml_params, config_params, template_params):
    """递归合并参数, 取模板参数，用通用配置更新，再用yaml更新"""
    merged = copy.deepcopy(template_params) if isinstance(template_params, dict) else template_params

    # 使用通用函数合并配置参数
    if config_params:
        merged = deep_merge_dicts(merged, config_params)

    # 使用通用函数合并YAML参数（优先级最高）
    if yaml_params:
        merged = deep_merge_dicts(merged, yaml_params)

    return merged


def sanitize_parameters(params, toplvl=True):
    """
    仅移除顶层的从默认模板中带出的name字段, 因为配置包含了name
    """
    if not params:
        return {}

    # 顶层处理
    if toplvl:
        if "name" in params:
            del params["name"]
        if "globalParams" in params:
            params["globalParams"] = json.dumps(params.get("globalParams", []))

    return params


def find_latest_version_dir(change_dir: Path, version_pattern) -> Path:
    """查找目录下最新的 yyyyMMdd 格式目录，兼容按年拆分的层级"""
    if not change_dir.exists():
        raise Exception(f"目录不存在, 请先创建该目录: {change_dir}")

    date_dirs = [d for d in change_dir.iterdir() if d.is_dir() and re.fullmatch(version_pattern, d.name)]
    for year_dir in [d for d in change_dir.iterdir() if d.is_dir()]:
        date_dirs.extend(
            sub_dir
            for sub_dir in year_dir.iterdir()
            if sub_dir.is_dir() and re.fullmatch(version_pattern, sub_dir.name)
        )
    date_dirs = sorted(date_dirs)
    if not date_dirs:
        raise Exception(f"未找到符合 {version_pattern} 格式的版本目录")

    return date_dirs[-1]


def load_project_tree(yaml_path, api, code_dir):
    """
    递归解析 YAML, 生成 Project/Workflow/Task 实例树, 支持多 project, 返回 Project 实例列表
    code_dir: 必须传入的代码根目录
    """

    with open(yaml_path, "r", encoding="utf-8-sig") as f:
        data = yaml.safe_load(f)
    if not isinstance(data, dict) or "projects" not in data:
        raise ValueError(f"YAML文件 [{yaml_path}] 顶层应为 projects 字段")

    projects = []
    for project in data["projects"]:
        project_name = project.get("name")
        proj_obj = Project(
            api=api,
            name=project_name,
            # code=project.get(project_name, None),
            definition=sanitize_parameters(project.get("params", {})),
            operation=project.get("operation", "查询"),
        )
        projects.append(proj_obj)

        workflows = []
        for workflow in project.get("workflows", []):
            # YAML参数>配置参数>模板参数
            definition_merged = merge_with_template(
                workflow.get("params", {}),
                DEFAULT_WORKFLOW_PARAMS,
                get_template("workflow"),
            )
            # 参数净化
            definition_merged = sanitize_parameters(definition_merged)
            workflow_name = workflow.get("name")
            wf_obj = Workflow(
                api=api,
                name=workflow_name,
                definition=definition_merged,
                operation=workflow.get("operation", "查询"),
                project=proj_obj,
            )
            workflows.append(wf_obj)

            tasks = []
            for task in workflow.get("tasks", []):
                taskType = task.get("params", {}).get("taskType", "").upper()
                # YAML参数>配置参数>模板参数
                definition_merged = merge_with_template(
                    task.get("params", {}),
                    DEFAULT_TASK_PARAMS.get(taskType, {}),
                    get_template("task", taskType),
                )
                # 参数净化
                definition_merged = sanitize_parameters(definition_merged)
                # 支持相同配置的任务组合为列表，仅name相关不同
                taskList = task.get("name")
                taskList = task.get("name") if isinstance(taskList, list) else [taskList]
                for task_name in taskList:
                    try:
                        task_obj = Task(
                            api=api,
                            name=task_name,
                            definition=definition_merged,
                            upstreamTasks=task.get("upstreamTasks", []),
                            operation=task.get("operation", "查询"),
                            workflow=wf_obj,
                            project=proj_obj,
                        )
                        tasks.append(task_obj)
                    except Exception as e:
                        logger.error(f"任务初始化失败: {project_name} / {workflow_name} / {task_name}\n{e}")

            # 设置子节点
            wf_obj.tasks = tasks

        # 设置子节点
        proj_obj.workflows = workflows

    return projects
