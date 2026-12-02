import argparse
import json
import re
from datetime import datetime
from pathlib import Path

from dolphin_config.api.dolphin_api import DolphinSchedulerAPI
from dolphin_config.api.project import Project
from dolphin_config.api.workflow import Workflow
from dolphin_config.cli import add_data_dir_argument
from dolphin_config.config import paths
from dolphin_config.config.logger import configure_logging, get_logger
from dolphin_config.config.settings import get_path

logger = get_logger(__name__)

INVALID_FILENAME_PATTERN = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def safe_name(name: str) -> str:
    name = INVALID_FILENAME_PATTERN.sub("_", str(name or "未命名"))
    name = name.strip().rstrip(".")
    return name or "未命名"


def export_workflow(
    project: Project,
    project_detail: dict,
    workflow_name: str,
    workflow_code: int,
    output_root: Path,
    env: str,
):
    workflow = Workflow(api=project.api, name=workflow_name, code=workflow_code, project=project)
    workflow_detail = workflow.getDefinition()

    export_data = {
        "meta": {
            "env": env,
            "exportTime": datetime.now().isoformat(timespec="seconds"),
        },
        "project": project_detail,
        "workflow": workflow_detail.get("processDefinition") or {},
        "schedule": workflow.schedule,
        "taskDefinitionList": workflow_detail.get("taskDefinitionList") or [],
        "processTaskRelationList": workflow_detail.get("processTaskRelationList") or [],
    }

    project_dir = output_root / "scheduler" / safe_name(project.name)
    project_dir.mkdir(parents=True, exist_ok=True)
    output_file = project_dir / f"{safe_name(workflow.name)}.json"
    with open(output_file, "w", encoding="utf-8") as file:
        json.dump(export_data, file, ensure_ascii=False, indent=4)
    logger.info(f"  导出成功: {output_file.relative_to(output_root)}")


def main():
    parser = argparse.ArgumentParser(description="导出 Dolphin 全量工作流配置")
    parser.add_argument("--env", "-e", type=str, required=True, help="环境 (dev, tst, uat, prod)")
    parser.add_argument(
        "--git-root",
        "-r",
        type=str,
        default=".",
        help="Git 代码根目录（**只用于解析 @ 开头的文件引用**，不决定导出位置）",
    )
    parser.add_argument(
        "--output-dir",
        type=str,
        default=None,
        help="导出根目录；缺省为运行根下的 output/",
    )
    add_data_dir_argument(parser)

    args = parser.parse_args()
    paths.set_data_dir(args.data_dir)

    repo_root = Path(args.git_root).resolve()
    # 导出位置与代码根解耦：产出物默认落在运行根下，可用 --output-dir 指定
    output_root = Path(args.output_dir).resolve() if args.output_dir else get_path("output_dir")

    try:
        configure_logging(args.env)
        logger.info("=" * 97)
        logger.info(f"参数: {args}")
        logger.info(f"输出目录: {output_root}")

        with DolphinSchedulerAPI.from_env(env=args.env, code_dir=repo_root.as_posix()) as api:
            project_code_map = api.childNameCodeMap
            if not project_code_map:
                logger.warning("未查询到任何项目")
                return

            total_projects = 0
            total_workflows = 0
            for project_name, project_code in project_code_map.items():
                total_projects += 1
                logger.info("┌" + "─" * 80)
                logger.info(f"│ 导出项目: {project_name}")

                project = Project(api=api, name=project_name, code=project_code, operation="查询")
                project_detail = project.getDefinition()
                workflow_code_map = project.childNameCodeMap
                if not workflow_code_map:
                    logger.info("  未查询到工作流，已跳过")
                    continue

                for workflow_name, workflow_code in workflow_code_map.items():
                    logger.info(f"  导出工作流: {workflow_name}")
                    export_workflow(project, project_detail, workflow_name, workflow_code, output_root, args.env)
                    total_workflows += 1

            logger.info("┌" + "─" * 80)
            logger.info(f"│ 导出完成: 项目 {total_projects} 个, 工作流 {total_workflows} 个")

    except Exception as e:
        logger.error(f"导出失败: {str(e)}", exc_info=True)


if __name__ == "__main__":
    main()
