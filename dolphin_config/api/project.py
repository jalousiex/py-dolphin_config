import json

from dolphin_config.api.dolphin_api import DolphinSchedulerAPI
from dolphin_config.config.logger import get_logger
from dolphin_config.utils.dict_tools import deep_merge_dicts

logger = get_logger(__name__)


class Project:
    def __init__(
        self,
        api: DolphinSchedulerAPI,
        name,
        code=None,
        definition=None,
        operation="查询",
        workflows=None,
    ):
        self.api = api
        self.name = name
        self.code = code
        self.operation = operation
        self.workflows = workflows or []
        self.definition = definition  # 配置中的原始定义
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
        endpoint = f"/projects/{self.code}/process-definition/simple-list"
        resp = self.api.request("GET", endpoint, params=None)
        dataList = resp.get("data", [])
        if dataList:
            self._childNameCodeMap = {item["name"]: item["code"] for item in dataList}
            return self._childNameCodeMap
        return {}

    def queryTaskByVal(self, searchTaskName=None, taskType=None, pageNo=1):
        """查询简单定义, 无参数等"""
        endpoint = f"/projects/{self.code}/task-definition"
        data = {
            "searchTaskName": searchTaskName,
            "taskType": taskType,
            "pageSize": 50,
            "pageNo": pageNo,
        }
        resp = self.api.request("GET", endpoint, params=data)
        return resp

    def queryTaskByCode(self, taskCode=None):
        """通过code获取定义"""
        if not taskCode:
            return
        endpoint = f"/projects/{self.code}/task-definition/{taskCode}"
        resp = self.api.request("GET", endpoint, json=None)
        return resp

    def saveTaskDefinition(self, workflowCode, taskObj, upstreamCodes: list = []):
        endpoint = f"/projects/{self.code}/task-definition/save-single"
        data = {
            "processDefinitionCode": workflowCode,
            "taskDefinitionJsonObj": json.dumps(taskObj),
            "upstreamCodes": ",".join([str(i) for i in upstreamCodes]),
        }
        headers = {"Content-Type": "application/x-www-form-urlencoded"}
        resp = self.api.request("POST", endpoint, data=data, headers=headers)
        return resp

    def deleteTaskByCode(self, taskCode=None):
        if not taskCode:
            return
        endpoint = f"/projects/{self.code}/task-definition/{taskCode}"
        resp = self.api.request("DELETE", endpoint, params=None)
        return resp

    def saveWorkflowTaskRelation(self, workflowCode, preTaskCode, postTaskCode):
        endpoint = f"/projects/{self.code}/process-task-relation"
        data = {
            "processDefinitionCode": workflowCode,
            "preTaskCode": preTaskCode,
            "postTaskCode": postTaskCode,
        }
        resp = self.api.request("POST", endpoint, json=data)
        return resp

    def deleteWorkflowTaskRelation(self, workflowCode, preTaskCode, postTaskCode):
        endpoint = f"/projects/{self.code}/process-task-relation/{workflowCode}/{preTaskCode}/{postTaskCode}"
        data = None
        resp = self.api.request("DELETE", endpoint, json=data)
        return resp

    def getDefinition(self, code=None):
        """通过code获取定义, 更新本实例"""
        endpoint = f"/v2/projects/{self.code or code}"
        resp = self.api.request("GET", endpoint, params=None)
        data = resp.get("data", {})
        self.definition_update(deep_merge_dicts(data, self.definition_resolved, allow_empty_override=False))
        return data

    def exist(self, name=None):
        code = self.api.childNameCodeMap.get(self.name or name)
        if code:
            self.code = code
            return True
        return False

    def create(self):
        endpoint = "/v2/projects"
        data = {"projectName": self.name}
        if isinstance(self.definition_resolved, dict):
            data.update(self.definition_resolved)
        resp = self.api.request("POST", endpoint, json=data)
        if not resp.get("success"):
            self.code = resp.get("data", {}).get("code")
        self.api.childNameCodeMap[self.name] = self.code
        return resp

    def update(self):
        endpoint = f"/v2/projects/{self.code}"
        data = {"projectName": self.name}
        if isinstance(self.definition_resolved, dict):
            data.update(self.definition_resolved)
        resp = self.api.request("PUT", endpoint, json=data)
        return resp

    def delete(self):
        logger.warning(f"禁止delete操作")
        return
        # resp = self.api.request("DELETE", "/v2/projects/{self.code}")

    def process(self, force_update=False):
        tip = f"{self.operation} 项目: {self.name}"
        logger.info(f"  {tip}")

        try:
            resp = None
            if not self.code:
                if self.exist():
                    self.getDefinition()
                    logger.info(f"  查询到code: {self.code}")
                else:
                    logger.info(f"  查询项目不存在")

            if self.operation == "新增":
                if not self.code:
                    resp = self.create()
                    if resp and resp.get("success"):
                        # self.grantProject(data_["userId"], data_["id"])
                        logger.info(f"  【提醒】已获取项目code, 但新项目需申请授权, 以免管理员编辑后无法操作")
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

            logger.info("*" * 53)
            # 处理子节点
            if self.code:
                for wf in self.workflows:
                    wf.process(force_update=force_update)
            elif self.workflows:
                logger.warning(f"  无法操作子节点, 请先进行新增，或申请授权")

        except Exception as e:
            logger.error(f"  >>>失败<<< {self.operation}: {e}")
            logger.info("*" * 53)
