import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from urllib.parse import urlencode

import requests

from dolphin_config.config.config import DEFAULT_ENV, get_dolphin_env
from dolphin_config.config.logger import get_logger
from dolphin_config.config.settings import get_setting, settings_path

logger = get_logger(__name__)

PLACEHOLDER_PATTERN = re.compile(r"\$\{([^${}]+)\}")
FILE_PATH_PATTERN = re.compile(r"^@(.+)$")

#: 映射键 → 查询方法的**命名契约**：`<key>` 由 `query_<key>()` 提供（见 `get_map_code`）。
#: 自 S31 起映射**不落盘**：只活在一次运行的实例内存里，需要留存时用 `dolphin-export-maps` 导出。
MAP_KEYS = ("datasource_map", "environment_map", "user_map")


class DolphinSchedulerAPI:
    DEFAULT_HEADERS = {"Content-Type": "application/json"}

    def __init__(self, base_url, token, env=None, code_dir=None, tenant_code=None):
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.env = env or DEFAULT_ENV
        # 从配置中动态加载的映射将延迟加载
        self._config_map = None
        # 代码根目录，用于读取@路径的文件
        self.code_dir = code_dir
        self._childNameCodeMap = {}
        # 增加用户映射字典
        self._userMap = None
        # 租户 code：显式传入即**预设**（跳过配置与自动判定）；为空则延迟到第一次用到时解析，见 tenant_code
        self._tenant_code = tenant_code

    @classmethod
    def from_env(cls, env=None, code_dir=None, tenant_code=None):
        """
        工厂方法：根据环境名自动获取配置并实例化 API, env 为空时默认 dev。
        """
        if env is None:
            env = DEFAULT_ENV
        conf = get_dolphin_env(env)
        return cls(conf["api_url"], conf["token"], env, code_dir, tenant_code)

    @property
    def config_map(self):
        """映射表缓存 —— **只活在本次运行**（S31 起不再读写运行根 `cache/`）。

        以空表起步：`get_map_code` 未命中就调 `query_<key>()` 实时取，取到后存在这里供本次运行复用。
        """
        if self._config_map is None:
            self._config_map = {map_key: {} for map_key in MAP_KEYS}
        return self._config_map

    @property
    def childNameCodeMap(self):
        """子节点列表"""
        if self._childNameCodeMap:
            return self._childNameCodeMap
        self._childNameCodeMap = self.query_project()
        if self._childNameCodeMap:
            return self._childNameCodeMap
        return {}

    def query_project(self, value_key="code"):
        """分页查询项目列表，字典value支持返回指定字段。"""
        endpoint = "/projects"
        page_no = 1
        project_map = {}

        while True:
            data = {"searchVal": "", "pageSize": 100, "pageNo": page_no}
            resp = self.request("GET", endpoint, params=data)
            page_data = resp.get("data", {}) or {}
            total_list = page_data.get("totalList", []) or []
            if total_list:
                project_map.update({item["name"]: item[value_key] for item in total_list})

            total_page = page_data.get("totalPage") or 0
            current_page = page_data.get("currentPage") or page_no
            if not total_list or current_page >= total_page:
                break
            page_no += 1

        return project_map

    def query_user_map(self):
        """查询用户ID"""
        endpoint = "/users/list"
        data = {"searchVal": "", "pageSize": 50, "pageNo": 1}
        resp = self.request("GET", endpoint, params=data)
        dataList = resp.get("data", [])
        if dataList:
            return {i["userName"]: i["id"] for i in dataList}
        return {}

    def query_datasource_map(self):
        endpoint = f"/datasources"
        data = {"searchVal": "", "pageSize": 100, "pageNo": 1}
        resp = self.request("GET", endpoint, params=data)
        dataList = resp.get("data", {}).get("totalList", [])
        if dataList:
            return {i["name"]: i["id"] for i in dataList}
        return {}

    def query_environment_map(self):
        endpoint = f"/environment/list-paging"
        data = {"searchVal": "", "pageSize": 30, "pageNo": 1}
        resp = self.request("GET", endpoint, params=data)
        dataList = resp.get("data", {}).get("totalList", [])
        if dataList:
            return {i["name"]: i["code"] for i in dataList}
        return {}

    def get_authed_project(self, user_id: int):
        """查询用户已授权的项目ID列表"""
        endpoint = "/projects/authed-project"
        data = {"userId": user_id}
        resp = self.request("GET", endpoint, params=data)
        raw = resp.get("data", []) or []
        # DolphinScheduler 返回 [{id, name}, ...] 或 [id, ...]，统一提取 id
        return [i["id"] if isinstance(i, dict) else i for i in raw]

    def get_authed_datasource(self, user_id: int):
        """查询用户已授权的数据源ID列表"""
        endpoint = "/datasources/authed-datasource"
        data = {"userId": user_id}
        resp = self.request("GET", endpoint, params=data)
        raw = resp.get("data", []) or []
        return [i["id"] if isinstance(i, dict) else i for i in raw]

    def grant_project(self, user_id: int, project_ids: str):
        """授权项目"""
        endpoint = "/users/grant-project"
        data = {"userId": user_id, "projectIds": project_ids}
        return self.request("POST", endpoint, params=data)

    def grant_datasource(self, user_id: int, datasource_ids: str):
        """授权数据源"""
        endpoint = "/users/grant-datasource"
        data = {"userId": user_id, "datasourceIds": datasource_ids}
        return self.request("POST", endpoint, params=data)

    def query_tenant_map(self):
        """查询租户列表，返回 {租户code: id}"""
        endpoint = "/tenants/list"
        data = {"searchVal": "", "pageSize": 30, "pageNo": 1}
        resp = self.request("GET", endpoint, params=data)
        raw = resp.get("data", []) or []
        data_list = raw.get("totalList", []) if isinstance(raw, dict) else raw
        return {i["tenantCode"]: i["id"] for i in data_list} if data_list else {}

    def tenant_code(self) -> str:
        """租户 code：**构造时显式传入** → **配置优先**；都没有时用 ``/tenants/list`` 自动取（**仅唯一租户**）。

        解析结果缓存在实例属性 ``_tenant_code`` 上（同一实例只解析一次）。
        平台租户不唯一（或一个都没有）时无从判定该用哪个 —— 报错，让使用者显式指定。
        """
        if self._tenant_code is None:
            code = get_setting("tenant_code")
            if not code:
                candidates = sorted(self.query_tenant_map())
                if len(candidates) != 1:
                    raise ValueError(
                        f"未配置 tenant_code，且无法自动判定用哪个：平台返回的租户为 {'、'.join(candidates) or '（空）'}。\n"
                        f"请在配置文件里指定 tenant_code：{settings_path()}\n"
                        '示例内容：{"tenant_code": "<租户 code>"}'
                    )
                code = candidates[0]
                logger.info(f"未配置 tenant_code，自动使用平台唯一租户：{code}")
            self._tenant_code = code
        return self._tenant_code

    def tenant_id(self) -> int:
        """租户 id（创建用户时用）：按 :meth:`tenant_code` 在租户列表里查 id，查不到返回 -1（无租户）。"""
        return self.query_tenant_map().get(self.tenant_code(), -1)

    def create_user(self, username, password, email, phone="", tenant_id=-1, state=1):
        """创建用户
        Args:
            username: 用户名
            password: 密码
            email: 邮箱
            phone: 手机号（可选）
            tenant_id: 租户ID，未指定时使用 -1（无租户）
            state: 用户状态，1=启用 0=停用
        """
        endpoint = "/users/create"
        data = {
            "userName": username,
            "userPassword": password,
            "email": email,
            "phone": phone,
            "tenantId": tenant_id,
            "state": state,
        }
        headers = {"Content-Type": "application/x-www-form-urlencoded"}
        return self.request("POST", endpoint, data=data, headers=headers)

    def get_map_code(self, map_key, name):
        """获取code"""
        code = self.config_map.get(map_key, {}).get(name)
        if not code:
            func = getattr(self, f"query_{map_key}")
            self._config_map[map_key] = func()
            code = self.config_map.get(map_key, {}).get(name)
        return code

    def _process_file_path(self, value: str, context=None) -> str:
        """处理@开头的文件路径"""
        if value.startswith("@"):
            file_path = value[1:]
            try:
                # 获取code_dir，它应该在DolphinSchedulerAPI实例中
                code_dir = self.code_dir
                if not code_dir:
                    logger.error("code_dir 未设置")
                    raise ValueError("code_dir 未设置")

                file_path_ = Path(code_dir) / file_path
                file_path = file_path_.as_posix()
                with open(file_path, "r", encoding="utf-8") as code_file:
                    content = code_file.read()
                return content
            except Exception as e:
                raise IOError(f"读取@引用文件报错: {str(e)}")
        return value

    def _resolve_placeholder(self, match, context=None):
        # 将 ${key} 转换为 cntx.key 形式保留类型, 实际如self.name
        key = match.group(1)
        supported_prefixes = ("project.", "workflow.", "name", "api.get_map_code")
        if any(key.startswith(prefix) for prefix in supported_prefixes):
            try:  # 先将converted替换进第1参数
                return eval(f"cntx.{key}", {"cntx": context})
            except Exception as e:
                logger.warning(f"替换失败: {key} -> {e}")
        else:
            logger.debug(f"参数替换: {context.__class__} {match.group(0)}, 已跳过")
            return match.group(0)  # 保留原始占位符

    def replace_placeholders(self, value, context=None):
        if value is None:
            return value
        context = context or self
        if isinstance(value, str):
            # 处理${}占位符, 全匹配的单独处理，支持解析为原类型
            if mt := PLACEHOLDER_PATTERN.fullmatch(value):
                value = self._resolve_placeholder(mt, context)
            # 部分匹配的，逐个替换
            else:
                for mt in PLACEHOLDER_PATTERN.finditer(value):
                    value = value.replace(mt[0], str(self._resolve_placeholder(mt, context)))
            # 处理@文件路径
            if isinstance(value, str) and value.startswith("@"):
                return self._process_file_path(value, context)
            return value  # 无匹配时直接返回原值
        elif isinstance(value, Mapping):
            return {k: self.replace_placeholders(v, context) for k, v in value.items()}
        elif isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
            return [self.replace_placeholders(v, context) for v in value]
        else:
            return value

    def request(self, method, path, params=None, data=None, json=None, headers={}):
        try:
            url = f"{self.base_url}/{path.lstrip('/')}"
            headers = self.DEFAULT_HEADERS | {"token": self.token} | headers

            if data is not None and headers.get("Content-Type") == "application/x-www-form-urlencoded":
                data = urlencode(data, doseq=True)

            resp = requests.request(method, url, params=params, data=data, json=json, headers=headers, timeout=10)
            resp.raise_for_status()
            try:
                return resp.json()
            except Exception as e:
                raise ValueError(f"JSON解析失败: {str(e)}, 返回url: {resp.url}...")
        except requests.exceptions.RequestException as e:
            # 处理请求相关异常（连接超时、HTTP错误等）
            raise ValueError(f"请求失败: {str(e)}")

    def __enter__(self):
        """上下文管理器**只为兼容既有调用点**（``with DolphinSchedulerAPI... as api:``）。

        自 S31 起不做任何事：映射不落盘，也不再在进入时预取三张表 ——
        预取会让只读命令（导出 / 备份）凭空多发 3 次请求；取用仍由 ``get_map_code`` 按需触发。
        """
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        # S31 起映射不再落盘，退出时无需收尾
        return None

    # ── 资源管理 ──────────────────────────────────────────────

    def query_resource_list(self, full_name: str = ""):
        """查询资源目录列表，full_name 为空时查根目录。"""
        endpoint = "/resources/list"
        params = {"type": "FILE", "fullName": full_name}
        resp = self.request("GET", endpoint, params=params)
        return resp.get("data", [])

    def query_resource_by_name(self, full_name: str):
        """按 fullName 精确查询单个资源/目录。"""
        endpoint = "/resources/query-by-name"
        params = {"fullName": full_name, "type": "FILE", "tenantCode": self.tenant_code()}
        resp = self.request("GET", endpoint, params=params)
        return resp.get("data")

    def create_resource_folder(self, name: str, current_dir: str, pid: int = -1):
        """创建资源目录。"""
        endpoint = "/resources/directory"
        data = {"type": "FILE", "pid": pid, "currentDir": current_dir, "name": name, "description": ""}
        headers = {"Content-Type": "application/x-www-form-urlencoded"}
        return self.request("POST", endpoint, data=data, headers=headers)

    def create_resource_file(self, name: str, suffix: str, current_dir: str, content: str, pid: int = -1):
        """创建资源文件（在线创建）。"""
        endpoint = "/resources/online-create"
        data = {
            "type": "FILE",
            "pid": pid,
            "currentDir": current_dir,
            "fileName": name,
            "suffix": suffix,
            "description": "",
            "content": content,
        }
        headers = {"Content-Type": "application/x-www-form-urlencoded"}
        return self.request("POST", endpoint, data=data, headers=headers)

    def view_resource(self, full_name: str):
        """查看资源文件内容，返回 {alias, content}。"""
        endpoint = "/resources/view"
        params = {"fullName": full_name, "skipLineNum": 0, "limit": 5000, "tenantCode": self.tenant_code()}
        resp = self.request("GET", endpoint, params=params)
        return resp.get("data")

    def update_resource_content(self, full_name: str, content: str):
        """更新资源文件内容。"""
        endpoint = "/resources/update-content"
        data = {"fullName": full_name, "content": content, "tenantCode": self.tenant_code()}
        headers = {"Content-Type": "application/x-www-form-urlencoded"}
        return self.request("PUT", endpoint, data=data, headers=headers)
