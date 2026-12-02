import argparse
import time
from pathlib import Path

from dolphin_config.api.dolphin_api import DolphinSchedulerAPI
from dolphin_config.api.project import Project
from dolphin_config.api.workflow import Workflow
from dolphin_config.cli import add_data_dir_argument
from dolphin_config.config import paths
from dolphin_config.config.logger import configure_logging, get_logger


def clean_duplicate_dependencies(api, proj_obj, wf_info, args):
    wf_code = wf_info.get("code")
    wf_name = wf_info.get("name")
    logger = get_logger(__name__)

    logger.info(f"开始处理工作流: {wf_name} (code: {wf_code})")

    wf_obj = Workflow(
        api=api,
        name=wf_name,
        code=wf_code,
        project=proj_obj,
        operation="更新",
    )
    defin = wf_obj.getDefinition()
    raw_relations = defin.get("processTaskRelationList") or []

    if not raw_relations:
        logger.info(f"工作流 {wf_name} 中没有任务依赖关系")
        return True

    original_count = len(raw_relations)

    seen_relations = set()
    unique_relations = set()
    duplicate_count = 0
    duplicate_details = []

    for rel in raw_relations:
        if not isinstance(rel, dict):
            continue
        rel_key = (rel.get("preTaskCode"), rel.get("postTaskCode"))
        relation_item = (rel.get("processDefinitionCode"), rel.get("preTaskCode"), rel.get("postTaskCode"))
        if any(item is None for item in relation_item):
            continue
        if rel_key not in seen_relations:
            seen_relations.add(rel_key)
            unique_relations.add(relation_item)
        else:
            duplicate_count += 1
            duplicate_details.append({"preTaskCode": rel.get("preTaskCode"), "postTaskCode": rel.get("postTaskCode")})

    if duplicate_count > 0:
        logger.info(
            f"工作流 {wf_name} 发现 {duplicate_count} 个重复依赖项 (原始: {original_count}, 去重后: {len(unique_relations)})"
        )

        wf_obj.relationList = unique_relations
        with wf_obj.workflow_update(force_update=True):
            update_resp = wf_obj.update_v1()

        if update_resp:
            logger.debug(f"更新API响应: {update_resp}")
            if update_resp.get("success"):
                logger.info(f"工作流 {wf_name} 依赖更新成功")
                return True
            else:
                error_msg = update_resp.get("msg") if update_resp else "未知错误"
                logger.error(f"工作流 {wf_name} 依赖更新失败: {error_msg}")
                return False
    else:
        logger.info(f"工作流 {wf_name} 无重复依赖项")
        return True


def main():
    parser = argparse.ArgumentParser(description="清理 Dolphin 工作流任务的重复依赖项")
    parser.add_argument("--git-root", "-r", type=str, default=".", help="Git 代码路径，用于相对引用的根目录")
    parser.add_argument("--env", "-e", type=str, required=True, help="环境 (dev, tst, prod)")
    parser.add_argument("--project-name", "-p", type=str, required=True, help="项目名称")
    parser.add_argument("--workflow-name", "-w", type=str, help="工作流名称，不指定则处理所有工作流")
    parser.add_argument("--dry-run", "-d", action="store_true", help="仅检查不执行，显示重复依赖信息")
    add_data_dir_argument(parser)

    args = parser.parse_args()
    paths.set_data_dir(args.data_dir)
    configure_logging(f"cleanTaskDeps-{args.env}")

    logger = get_logger(__name__)

    try:
        with DolphinSchedulerAPI.from_env(env=args.env, code_dir=Path(args.git_root).as_posix()) as api:
            proj_obj = Project(
                api=api,
                name=args.project_name,
                operation="查询",
            )
            proj_obj.exist()

            wf_objs = [{"code": code, "name": name} for name, code in proj_obj.childNameCodeMap.items()]
            logger.info(f"项目 {proj_obj.name} 共发现 {len(wf_objs)} 个工作流")

            if args.workflow_name:
                wf_objs = [wf for wf in wf_objs if wf.get("name") == args.workflow_name]

            if not wf_objs:
                logger.info(f"项目 {proj_obj.name} 未发现工作流 {args.workflow_name}")
                return

            results = {"success": 0, "failed": 0, "skipped": 0}

            for wf_info in wf_objs:
                if args.dry_run:
                    wf_obj = Workflow(
                        api=api,
                        name=wf_info.get("name"),
                        code=wf_info.get("code"),
                        project=proj_obj,
                        operation="查询",
                    )
                    defin = wf_obj.getDefinition()
                    raw_relations = defin.get("processTaskRelationList") or []

                    seen_relations = set()
                    duplicate_count = 0

                    for rel in raw_relations:
                        if not isinstance(rel, dict):
                            continue
                        rel_key = (rel.get("preTaskCode"), rel.get("postTaskCode"))
                        if rel_key in seen_relations:
                            duplicate_count += 1
                        else:
                            seen_relations.add(rel_key)

                    if duplicate_count > 0:
                        logger.info(f"[检查] 工作流 {wf_info.get('name')} 有 {duplicate_count} 个重复依赖项")
                        results["skipped"] += 1
                    else:
                        logger.info(f"[检查] 工作流 {wf_info.get('name')} 无重复依赖项")
                else:
                    success = clean_duplicate_dependencies(api, proj_obj, wf_info, args)
                    if success:
                        results["success"] += 1
                    else:
                        results["failed"] += 1
                    time.sleep(0.5)

            logger.info("=" * 60)
            logger.info(f"处理完成: 成功 {results['success']}, 失败 {results['failed']}, 跳过 {results['skipped']}")

    except Exception as e:
        logger.error(f"处理失败: {str(e)}", exc_info=True)


if __name__ == "__main__":
    main()
