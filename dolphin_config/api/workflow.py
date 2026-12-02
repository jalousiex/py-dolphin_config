import json
from contextlib import contextmanager

from dolphin_config.api.dolphin_api import DolphinSchedulerAPI
from dolphin_config.config.logger import get_logger
from dolphin_config.utils.dict_tools import deep_merge_dicts

logger = get_logger(__name__)


class Workflow:
    def __init__(
        self,
        api: DolphinSchedulerAPI,
        name,
        code=None,
        definition=None,
        operation="查询",
        tasks=None,
        project=None,
    ):
        self.api = api
        self.name = name
        self.code = code
        self.taskDefinList = []
        self.relationList = set()
        self.schedule = {}
        self.operation = operation
        self.tasks = tasks or []
        self.project = project
        self.definition = definition  # 配置中的原始定义
        self._release_state = None  # 远端发布状态
        self._schedule_state = None  # 远端调度状态
        self._update_time = None  # 远端更新时间
        self._childNameCodeMap = {}
        self._definition = None

    @property
    def definition_resolved(self):
        if not self._definition:
            self._definition = self.api.replace_placeholders(self.definition, self)
        return self._definition

    def definition_update(self, new_params):
        self._definition = self.api.replace_placeholders(new_params, self)

    @property
    def childNameCodeMap(self):
        """子节点列表"""
        if self._childNameCodeMap:
            return self._childNameCodeMap
        endpoint = f"/projects/{self.project.code}/process-definition/query-task-definition-list"
        data = {"processDefinitionCode": self.code}
        resp = self.api.request("GET", endpoint, params=data)
        dataList = resp.get("data", [])
        if dataList:
            self._childNameCodeMap = {item["name"]: item["code"] for item in dataList}
            return self._childNameCodeMap
        return {}

    @contextmanager
    def workflow_update(self, force_update):
        if not force_update or self._release_state == "OFFLINE":
            yield
            return

        try:
            resp = self.release("OFFLINE")
            if resp and resp.get("success"):
                self.release_state = "OFFLINE"
                logger.info(f"  >>>注意<<< 指令为强制, 当前状态为上线, 已成功下线")
            yield  # 执行子任务
        finally:
            resp = self.release(self._release_state) if self._release_state == "ONLINE" else None
            if resp and resp.get("success"):
                logger.info(f"  >>>注意<<< 成功恢复工作流 发布 为上线状态")
            resp = self.releaseSchedule() if self._schedule_state == "ONLINE" else None
            if resp and resp.get("success"):
                logger.info(f"  >>>注意<<< 成功恢复工作流 定时 为上线状态")

    def release(self, releaseState):
        endpoint = f"/projects/{self.project.code}/process-definition/{self.code}/release"
        data = {"name": self.name, "releaseState": releaseState}
        resp = self.api.request("POST", endpoint, params=data)
        return resp

    def releaseSchedule(self):
        if not self.schedule:
            self.getSchedule()
        sid = self.schedule.get("id")
        if not sid:
            raise Exception("调度定时ID不存在")
        endpoint = f"/projects/{self.project.code}/schedules/{sid}/online"
        resp = self.api.request("POST", endpoint, params=None)
        return resp

    def getSchedule(self):
        endpoint = f"/projects/{self.project.code}/schedules"
        data = {
            "processDefinitionCode": self.code,
            "pageSize": 10,
            "pageNo": 1,
        }
        resp = self.api.request("GET", endpoint, params=data)
        if resp.get("success"):
            sch = resp.get("data", {}).get("totalList", [])
            if sch:
                self.schedule = sch[0]
                self._schedule_state = self.schedule.get("releaseState")
                return True
        return False

    def getDefinition(self, code=None):
        """通过code获取定义, 更新本实例"""
        endpoint = f"/projects/{self.project.code}/process-definition/{self.code or code}"
        # endpoint = f"/v2/workflows/{self.code}"
        resp = self.api.request("GET", endpoint, json=None)
        defin = resp.get("data", {}) or {}

        self.relationList = {
            (rel.get("processDefinitionCode"), rel.get("preTaskCode"), rel.get("postTaskCode"))
            for rel in defin.get("processTaskRelationList") or []
            if isinstance(rel, dict)
            and rel.get("processDefinitionCode") is not None
            and rel.get("preTaskCode") is not None
            and rel.get("postTaskCode") is not None
        }
        self.taskDefinList = defin.get("taskDefinitionList")
        data = defin.get("processDefinition") or {}
        self.release_state = self._release_state = data.get("releaseState")
        # self._schedule_state = data.get("scheduleReleaseState")  # 工作流是上线时，返回一直为null
        self.getSchedule()  # 获取调度状态, 会更新self._schedule_state
        self._update_time = data.get("updateTime")
        if isinstance(self.definition_resolved, dict) and "globalParamList" in self.definition_resolved:
            del self.definition_resolved["globalParamList"]
        self.definition_update(deep_merge_dicts(data, self.definition_resolved, allow_empty_override=False))
        return defin

    def exist(self, name=None):
        code = self.project.childNameCodeMap.get(name or self.name)
        if code:
            self.code = code
            return True
        return False

    def create(self):
        if self.exist():
            return
        # endpoint = f"/projects/{self.project.code}/process-definition"
        endpoint = "/v2/workflows"
        data = {"name": self.name}
        if isinstance(self.definition_resolved, dict):
            data.update(self.definition_resolved)
        resp = self.api.request("POST", endpoint, json=data)
        if resp.get("success"):
            defin = resp.get("data", {})
            self.code = defin.get("code")
            self.getDefinition()  # 更新本实例
            self.project.childNameCodeMap[self.name] = self.code
        return resp

    def _filter_relations(self):
        """过滤重复和无效的依赖关系"""
        codes = set(self.childNameCodeMap.values())
        relationSet = set()
        for rel in self.relationList:
            if isinstance(rel, dict):
                workflow_code = rel.get("processDefinitionCode")
                pre_task_code = rel.get("preTaskCode")
                post_task_code = rel.get("postTaskCode")
            elif isinstance(rel, (tuple, list)) and len(rel) >= 3:
                workflow_code, pre_task_code, post_task_code = rel[0], rel[1], rel[2]
            else:
                continue

            if pre_task_code is None or post_task_code is None:
                continue
            if pre_task_code == 0 or (pre_task_code in codes and post_task_code in codes):
                relationSet.add((workflow_code or self.code, pre_task_code, post_task_code))
        self.relationList = relationSet

    def update(self):
        """更新工作流定义（仅支持更新工作流信息）"""
        endpoint = f"/v2/workflows/{self.code}"

        self._filter_relations()

        data = {"name": self.name}
        if isinstance(self.definition_resolved, dict):
            data.update(self.definition_resolved)

        resp = self.api.request("PUT", endpoint, json=data)
        return resp

    def update_v1(self):
        """使用 v1 端点更新工作流（支持更新任务定义和依赖关系）"""
        endpoint = f"/projects/{self.project.code}/process-definition/{self.code}"

        self._filter_relations()

        relation_list = [
            {
                "processDefinitionCode": workflow_code,
                "preTaskCode": pre_task_code,
                "postTaskCode": post_task_code,
            }
            for workflow_code, pre_task_code, post_task_code in self.relationList
        ]

        data = {"name": self.name}
        if isinstance(self.definition_resolved, dict):
            data.update(self.definition_resolved)
        data["processDefinitionCode"] = self.code
        data["taskDefinitionJson"] = json.dumps(self.taskDefinList, ensure_ascii=False)
        data["taskRelationJson"] = json.dumps(relation_list, ensure_ascii=False)

        headers = {"Content-Type": "application/x-www-form-urlencoded"}
        resp = self.api.request("PUT", endpoint, data=data, headers=headers)
        return resp

    def delete(self):
        logger.warning(f"禁止delete操作")
        return
        # resp = self.api.request("DELETE", "/v2/workflows/{self.code}")

    def process(self, force_update=False):
        tip = f"{self.operation} 工作流: {self.name}"
        logger.info(f"  {tip}")

        try:
            resp = None
            if not self.code:
                if self.exist():
                    self.getDefinition()
                    logger.info(
                        f"  查询到code: {self.code}, 更新时间: {self._update_time}, "
                        f"状态: {self._release_state}, 调度: {self._schedule_state}"
                    )
                    if self.operation == "新增" and (not self.api.env == "prod" or force_update):
                        self.operation = "查询"  # 新增时查询到已存在的工作流，自动切换为查询，避免误操作覆盖工作流变量
                        logger.info(f"  自动进行查询")
                else:
                    logger.info(f"  查询工作流不存在")
                    if self.operation == "更新" and (not self.api.env == "prod" or force_update):
                        self.operation = "新增"
                        logger.info(f"  自动进行新增")
                    elif self.operation == "更新" and self._release_state == "ONLINE" and not force_update:
                        raise Exception(f"  工作流已发布，无法直接操作")

            if self.operation == "新增":
                if not self.code:
                    resp = self.create()
            elif self.operation == "更新":
                if self.code:
                    resp = self.update()
                else:
                    logger.warning("   code未初始化, 无法调用")

            if resp and resp.get("success"):
                logger.info(f"  {self.operation} 【成功】")
            elif resp:
                logger.critical(f"  {self.operation} 失败: {resp.get('msg')}")
            else:
                logger.info(f"  {self.operation} 已跳过")

            logger.info("─" + "─" * 38)
            # 处理子节点
            with self.workflow_update(force_update):
                if self.code:
                    for task in self.tasks:
                        task.process(force_update=force_update)

                elif self.tasks:
                    logger.warning(f"  工作流编码为空, 请先进行新增，或申请授权")

        except Exception as e:
            logger.error(f"  >>>失败<<< {self.operation}: {e}")
            logger.info("─" + "─" * 38)
