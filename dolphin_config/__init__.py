"""DolphinScheduler 调度对象批量管理（项目 / 工作流 / 任务）。

⚠️ **本模块只放版本号，禁止导入任何子模块**（硬约束 C2）：
依赖图存在真实环 —— ``dolphin_config.config.yaml_handler`` → ``dolphin_config.api.project`` /
``.task`` / ``.workflow``，而 ``dolphin_config.api.dolphin_api`` → ``dolphin_config.config.config``
（靠函数内延迟导入规避）。
若在此聚合导入，console 入口点导入本包时会立刻踩循环导入。
"""

__version__ = "0.1.1"
