import json

from dolphin_config.api.dolphin_api import DolphinSchedulerAPI
from dolphin_config.config.logger import get_logger
from dolphin_config.config.settings import settings_path
from dolphin_config.utils.dict_tools import deep_merge_dicts

logger = get_logger(__name__)


class Task:
    def __init__(
        self,
        api: DolphinSchedulerAPI,
        name,
        definition=None,
        upstreamTasks=[],
        operation="查询",
        workflow=None,
        project=None,
    ):
        self.api = api
        self.name = name
        self.code = None
        self.operation = operation
        self.workflow = workflow
        self.project = project
        self.upstreamTasks = upstreamTasks  # 配置中的依赖名称
        self.definition = definition  # 配置中的原始定义
        self._upstreamCodes = set()  # 缓存当前配置的依赖
        self._definition = None  # 缓存解析后的定义

    @property
    def definition_resolved(self):
        """解析本地配置定义, 包含替换占位符后的内容，处理@及变量"""
        if not self._definition:
            self._definition = self.api.replace_placeholders(self.definition, self)
        return self._definition

    @definition_resolved.setter
    def definition_resolved(self, new_params):
        """更新解析后的定义, 包含替换占位符后的内容，处理@及变量"""
        self._definition = self.api.replace_placeholders(new_params, self)

    def getUpstreamCodes(self):
        """通过名称获取code, 依赖exist初始化nameCodeMap"""
        if self._upstreamCodes:
            return self._upstreamCodes

        if self.upstreamTasks:
            upstreamTasks = self.upstreamTasks if isinstance(self.upstreamTasks, list) else [self.upstreamTasks]
            for name in upstreamTasks:
                code = self.workflow.childNameCodeMap.get(name)
                if code:
                    self._upstreamCodes.add(code)
                else:
                    logger.warning(f"依赖任务的code不存在: {name}")
            return self._upstreamCodes
        return set()

    def genTaskCodeList(self, genNum=1):
        """生成新的自增code"""
        endpoint = f"/projects/{self.project.code}/task-definition/gen-task-codes"
        data = {"genNum": genNum}
        resp = self.api.request("GET", endpoint, params=data)
        codes = resp.get("data", [])
        if not codes:
            raise ValueError(f"获取自增任务编码失败: {resp.get('msg')}")
        return codes

    def getDefinition(self, code=None, merge_local=False):
        """通过code获取服务器定义, 按需合并本地定义"""
        resp = self.project.queryTaskByCode(self.code or code)
        defin = resp.get("data") or {}

        if merge_local:
            self.definition_resolved = deep_merge_dicts(defin, self.definition_resolved, allow_empty_override=False)
        else:
            self.definition_resolved = defin

        task_relations = {
            (rel.get("processDefinitionCode"), rel.get("preTaskCode"), rel.get("postTaskCode"))
            for rel in defin.get("processTaskRelationList") or []
            if isinstance(rel, dict)
            and rel.get("processDefinitionCode") is not None
            and rel.get("preTaskCode") is not None
            and rel.get("postTaskCode") is not None
        }
        self.workflow.relationList |= task_relations
        return self.definition_resolved

    def exist(self, name=None):
        code = self.workflow.childNameCodeMap.get(self.name or name)
        if code:
            self.code = code
            return True
        return False

    def create(self):
        endpoint = f"/projects/{self.project.code}/task-definition/save-single"
        # endpoint = "/v2/tasks" # 未实现
        code = self.genTaskCodeList()[0]
        task_data = {"code": code, "name": self.name}
        if isinstance(self.definition_resolved, dict):
            task_data.update(self.definition_resolved)
        upstream_codes = self.getUpstreamCodes()
        data = {
            "processDefinitionCode": self.workflow.code,
            "taskDefinitionJsonObj": json.dumps(task_data, ensure_ascii=False),
            "upstreamCodes": ",".join([str(i) for i in upstream_codes]),
        }
        headers = {"Content-Type": "application/x-www-form-urlencoded"}
        resp = self.api.request("POST", endpoint, data=data, headers=headers)
        if resp.get("success"):
            defin = resp.get("data", {})
            self.code = defin.get("code")
            self.getDefinition()  # 更新本实例
            self.workflow.childNameCodeMap[self.name] = self.code
        return resp

    def update(self):
        # endpoint = f"/projects/{self.project.code}/task-definition/{self.code}"
        endpoint = f"/projects/{self.project.code}/task-definition/{self.code}/with-upstream"
        # endpoint = "/v2/tasks" # 未实现

        codes = set(self.workflow.childNameCodeMap.values())
        self.workflow.relationList = {
            rel for rel in self.workflow.relationList if rel[1] == 0 or (rel[1] in codes and rel[2] in codes)
        }
        relation_list = {rel for rel in self.workflow.relationList if rel[1] == self.code or rel[2] == self.code}
        # 集合取并集
        upstream_codes = self.getUpstreamCodes() | {
            pre_task_code
            for _, pre_task_code, post_task_code in relation_list
            if post_task_code == self.code and pre_task_code != 0
        }
        data = {
            "taskDefinitionJsonObj": json.dumps(self.definition_resolved, ensure_ascii=False),
            "upstreamCodes": ",".join([str(i) for i in upstream_codes]),
        }
        headers = {"Content-Type": "application/x-www-form-urlencoded"}
        resp = self.api.request("PUT", endpoint, data=data, headers=headers)

        if resp.get("success"):
            self.workflow.relationList = {rel for rel in self.workflow.relationList if rel[2] != self.code} | {
                (self.workflow.code, pre_task_code, self.code) for pre_task_code in upstream_codes
            }
        return resp

    def delete(self):
        relation_list = {rel for rel in self.workflow.relationList if rel[1] == self.code or rel[2] == self.code}
        for workflow_code, pre_task_code, post_task_code in relation_list:
            resp = self.project.deleteWorkflowTaskRelation(workflow_code, pre_task_code, post_task_code)
            if not resp.get("success"):
                return resp

        endpoint = f"/projects/{self.project.code}/task-definition/{self.code}"
        resp = self.api.request("DELETE", endpoint, params=None)
        if resp.get("success") and self.name in self.workflow.childNameCodeMap:
            self.workflow.relationList -= relation_list
            del self.workflow.childNameCodeMap[self.name]
        return resp

    def disable(self):
        endpoint = f"/projects/{self.project.code}/task-definition/{self.code}/release"
        data = {"releaseState": "OFFLINE"}
        resp = self.api.request("POST", endpoint, params=data)
        return resp

    def process(self, force_update=False):
        taskType = self.definition.get("taskType")
        tip = f"{self.operation} {taskType} 任务: {self.name}"
        logger.info(f"   ★  {tip}")

        # SQL 默认值已移出包内（硬约束 C7）：缺配置在执行期报错给指引，纯打印路径不受影响（硬约束 C8）
        if taskType == "SQL" and self.operation in ("新增", "更新"):
            task_params = self.definition.get("taskParams") or {}
            missing = [k for k in ("datasource", "sql") if not task_params.get(k)]
            if missing:
                raise ValueError(
                    f"SQL 任务缺少默认配置: {'、'.join(missing)}。请在工作区配置里设置"
                    " sql_datasource_map_key（默认数据源）与 sql_task_path（默认脚本路径），"
                    "或在 YAML 里显式给出 taskParams.datasource / taskParams.sql 后重试。\n"
                    f"配置文件: {settings_path()}"
                )

        try:
            resp = None
            if not self.code:
                if self.exist():
                    self.getDefinition(merge_local=self.operation in ["新增", "更新"])
                    logger.info(f"      查询到code: {self.code}")
                    if (
                        self.operation == "新增"
                        and (not self.api.env == "prod" or force_update)
                        and taskType not in ["DEPENDENT"]
                    ):
                        self.operation = "更新"
                        logger.info(f"      自动进行更新")
                else:
                    logger.info(f"      查询任务不存在")
                    if self.operation == "更新" and (not self.api.env == "prod" or force_update):
                        self.operation = "新增"
                        logger.info(f"      自动进行新增")

            if self.workflow.release_state == "ONLINE":
                logger.warning("      工作流已发布，无法修改，确认操作请添加 -f 参数！")
            elif self.operation == "新增":
                if not self.code:
                    resp = self.create()
                else:
                    logger.info(f"      查询任务已存在")
            elif self.operation == "更新":
                if self.code:
                    resp = self.update()
                else:
                    logger.warning("      code未初始化, 无法调用")
            elif self.operation == "删除":
                if self.code:
                    resp = self.delete()
                else:
                    logger.warning("      查询任务不存在, 无法删除")
            elif self.operation == "禁用":
                if self.code:
                    resp = self.disable()
                else:
                    logger.warning("      查询任务不存在, 无法禁用")

            if resp and resp.get("success"):
                logger.info(f"      {self.operation} 【成功】")
            elif resp:
                logger.critical(f"      {self.operation} 失败: {resp.get('msg')}")
            else:
                logger.info(f"      {self.operation} 已跳过")

        except Exception as e:
            logger.error(f"      >>>失败<<< {self.operation}: {e}")

    def process_SEATUNNEL(self):
        """根据必要参数, 生成seatunnel任务的配置文件"""
        # TODO 待完善
