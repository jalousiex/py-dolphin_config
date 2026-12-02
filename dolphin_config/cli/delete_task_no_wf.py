import argparse
import json
import time
from pathlib import Path

from dolphin_config.api.dolphin_api import DolphinSchedulerAPI
from dolphin_config.api.project import Project
from dolphin_config.api.workflow import Workflow
from dolphin_config.cli import add_data_dir_argument
from dolphin_config.config import paths
from dolphin_config.config.logger import configure_logging, get_logger
from dolphin_config.config.settings import get_path
from dolphin_config.config.yaml_handler import get_template


def main():
    parser = argparse.ArgumentParser(description="更新 Dolphin 任务")
    parser.add_argument("--git-root", "-r", type=str, default=".", help="Git 代码路径，用于相对引用的根目录")
    parser.add_argument("--env", "-e", type=str, required=True, help="环境 (dev, tst, prod)")
    parser.add_argument("--project-name", "-p", type=str, required=True, help="项目名称")
    add_data_dir_argument(parser)

    args = parser.parse_args()
    paths.set_data_dir(args.data_dir)

    configure_logging(f"delTaskNoWf-{args.env}")
    logger = get_logger(__name__)

    try:
        with DolphinSchedulerAPI.from_env(env=args.env, code_dir=Path(args.git_root).as_posix()) as api:
            proj_obj = Project(
                api=api,
                name=args.project_name,
                operation="查询",
            )
            if not proj_obj.exist():
                logger.error(f"项目 {proj_obj.name} 不存在")
                return
            pageNo = 1
            tasksNoWf = []
            while True:
                fn = get_path("logs_dir") / "taskBak" / f"delTaskNoWf-{api.env}-{time.strftime('%Y%m%d-%H%M%S')}.json"
                fn.parent.mkdir(parents=True, exist_ok=True)
                resp = proj_obj.queryTaskByVal(pageNo=pageNo)
                if resp and resp.get("success"):
                    tasks = resp.get("data", {}).get("totalList", [])
                    if len(tasks) == 0:
                        break
                    pageNo += 1
                    for task in tasks:
                        if task["processDefinitionCode"] == 0:
                            task_obj = proj_obj.queryTaskByCode(task["taskCode"]).get("data", {})
                            tasksNoWf.append(task_obj) if task_obj else None
                            # logger.info(f"发现：{task_obj['name']}:{task_obj['code']}")
                else:
                    raise Exception(f"查询任务失败: {resp.get('msg')}")

            if tasksNoWf:
                logger.info(f"项目 {proj_obj.name} 累计发现 {len(tasksNoWf)} 个未关联工作流的任务")
                with open(fn.as_posix(), "a", encoding="utf-8") as f:
                    json.dump(tasksNoWf, f, ensure_ascii=False, indent=4)
                    logger.info(f"备份写入 {fn} 成功")
                    print()

                # 空白工作流
                wf_obj_ = Workflow(api=api, name=None, project=proj_obj)

                for task_obj in tasksNoWf:
                    try:
                        tip = f"code: {task_obj['code']}, name: {task_obj['name']}"
                        resp = proj_obj.deleteTaskByCode(task_obj["code"])
                        if resp and resp.get("success"):
                            logger.info(f"任务 {tip} 删除成功")
                        elif relList := task_obj.get("processTaskRelationList"):
                            wfCodes = {}
                            # upstreamCodes = set()
                            for rel in relList:
                                wfcode = rel["processDefinitionCode"]
                                if wfcode in wfCodes:
                                    continue
                                defin = wf_obj_.getDefinition(code=wfcode)
                                if defin:
                                    wfCodes[wfcode] = defin.get("processDefinition", {}).get("name")
                                    # upstreamCodes.add(rel["preTaskCode"])
                                else:
                                    resp = proj_obj.deleteWorkflowTaskRelation(
                                        wfcode, rel["preTaskCode"], rel["postTaskCode"]
                                    )
                                    if resp and resp.get("success"):
                                        logger.info(
                                            f"任务 {tip} 的依赖关系 {rel['preTaskCode']}-{rel['postTaskCode']} 的工作流不存在 {wfcode}, 删除成功"
                                        )
                                    else:
                                        logger.error(
                                            f"任务 {tip} 的依赖关系 {rel['preTaskCode']}-{rel['postTaskCode']} 的工作流不存在 {wfcode}, 删除失败: {resp.get('msg')}"
                                        )

                    except Exception as e:
                        logger.error(f"任务 {tip} 执行失败: {str(e)}")
                    time.sleep(0.3)

            else:
                logger.info(f"项目 {proj_obj.name} 未发现未关联工作流的任务")

    except Exception as e:
        logger.error(f"项目 {proj_obj.name} 处理失败: {str(e)}")


if __name__ == "__main__":
    # 用法示例 dolphin-delete-task-no-wf --e dev -p example-dw
    main()
