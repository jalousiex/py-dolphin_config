# AGENTS.md — py-dolphin_config AI 指令

Python CLI：按 YAML 配置批量管理 DolphinScheduler 的项目 / 工作流 / 任务；已打包为可安装 whl。

> **本机开发过程**：`.claude\plan\` 存放本机阶段卡、状态和验收记录，不入库。若当前工作区已有阶段卡，阶段任务按卡推进；没有本地阶段卡时以用户请求为准，不为普通任务补建计划。
> 项目协作约定见 `.claude\rules\stage-protocol-阶段推进协议.md`；本机阶段推进流程按需参照。

## 硬约束（违反即为错误方案；理由见各条说明）

- **C2** 包的 `__init__.py` **只放 `__version__`，禁止聚合导入**（依赖图有真实环）。
- **C3** wheel 内容**靠构建断言把关**：模板随包；不得含 `config/cache/`、`__pycache__/`、`*.pyc`。
- **C4** 不做顺手改进：不改业务逻辑、默认参数、模板内容、日志格式。
- **C5** 模板的**包内副本是唯一真身**，仓库根不留第二份。
- **C6** 不在代码 / 文档 / 构建产物中新增真实 token（**含仓库内文件**如 `内网信息.md`）。
- **C7** 包内不得含实例化内容（凭证 / 平台地址 / 机器专属路径），`scripts/build_package.py` 内容断言兜底。
- **C8** 缺配置只**报错给指引**，不交互、不落盘；**禁止**在 import 期或纯打印路径触发校验。
- **C9** 运行根下的 `settings.json` **不放凭证与平台地址**（token / api_url 只走环境变量）。
- **C10** 配置只允许**两层**：模块默认值（`config/settings.py` 的 `SETTINGS_DEFAULTS`）→ 运行根 `settings.json`；环境变量**只**给凭证与平台地址；业务代码**不得散落 `os.getenv`**（只许 `config.py` / `settings.py` / `logger.py`）。
- **C11** 运行资产（配置 / 日志 / 模板 / 产出）挂**唯一运行根 base**，三层解析：用户目录 → `<CWD>/dolphin.json`
  工作区指针 → `--data-dir`（最高）；解析**唯一**在 `config/paths.py`（只依赖标准库、不读 `settings.json`，否则成环），
  取目录一律 `settings.get_path()`，**不得自己拼路径、不得在 import 期落盘**。
- ~~**C1** 运行期数据 CWD 相对~~ **已废（2026-09-15，由 C11 取代），勿复活**；理由见 README「运行数据与日志」。

## 业务不变量（改 `api/` `config/` 前必读）

- 合并优先级固定：**模板 < config 默认值 < YAML 显式配置**；`DEFAULT_TASK_PARAMS` / `DEFAULT_WORKFLOW_PARAMS` **不进配置**。
- `${...}` 占位符与 `@` 文件引用是**核心能力**（`api/dolphin_api.py`），递归覆盖字符串 / 字典 / 列表；`@` 用 `code_dir` 解析。
- **prod 下「新增 / 更新」自动转换与 `force-update` 属高风险路径**，除非修缺陷不改其决策路径。
- 删除项目 / 工作流 / 任务是**受限操作**，未明确要求不得启用或扩展。
- 任务依赖靠 `workflow.childNameCodeMap` + `upstreamTasks` 名称解析，不绕过。
- 改 `Project` / `Workflow` / `Task` 的 `process` 时，保持 `exist → getDefinition → create / update` 顺序自洽。
- 合并复用 `merge_with_template` / `sanitize_parameters` / `deep_merge_dicts`，不在新位置复制一套。
- 接口请求统一走 `DolphinSchedulerAPI.request`（headers / token / 异常 / 超时）。
- 三张映射表（`datasource_map` / `environment_map` / `user_map`，键表在 `api/dolphin_api.py` 的 `MAP_KEYS`）
  **不落盘**：按需实时查接口、只缓存在 API 实例内存里；要留存用 `dolphin-export-maps` 导出。

## 工程约定

- **工具链统一 uv**（构建 `python scripts\build_package.py`、开发 `uv sync`）；安装**两形态**（日常终端
  `uv tool install --force <wheel>`；某项目的终端与 tasks 用 `uv pip install -e "<本仓目录>"`）——
  命令、自检与源注意事项见 `README.md`「快速开始 / 构建与安装」；
  `uv` 缺失时构建直接报错、**不回落 pip**；唯一 pip 例外是 `--with-deps` 的 `pip download`，别顺手"统一"掉；
  `uv.lock` 已入库且**记录源地址**，换源后必须重跑 `uv lock`。
- 依赖只用标准库 + `requests` + `PyYAML`；**不引新库**，**不把同步请求流改异步**。
- 保持轻量类封装、显式属性、**中文过程日志**、`argparse` 参数风格（`env` / `git-root` / `config` / `force-update`）。
- 新增写盘一律经 `settings.get_path()`，`mkdir` 放在**真正要写的那一刻**；导出物（`output/`）是给人看的产物，不是运行依赖。
- **默认不直连真实 DolphinScheduler 接口**（除非明确要求执行）；优先静态检查、参数校验、`--help`。
- 改了默认参数 / 模板 / CLI 说明，**同步更新 `README.md`**。

## 懒加载索引（细节不在本文件；要动手就按需查）

| 要查什么 | 去哪里 |
|---|---|
| 本机阶段计划（不入库） | `.claude\plan\PLAN.md` |
| 本机验收锚点 / 状态表 / 门禁 / 遗留事项 | `.claude\plan\status.md` §3 |
| 本机下一步开工点 / 各阶段卡 | `.claude\plan\stages.md` §9 |
| 配置分层 / 环境变量契约 / 运行根 base / 映射与运行数据落点 | 本文件 C9–C11、README「配置」「运行数据与日志」、`dolphin_config/config/paths.py` |
| 安装 / 构建 / 命令用法 / 环境变量 / uv 源与例外 | `README.md` |
| 改名行为基线（S32） | 本机阶段记录 `.claude\plan\stages.md` §9（如存在） |
| 本组织专属值（平台地址、常用资源名）—— **不进包** | `内网信息.md` |
| 长期口径与协作约定（**本机私有，不入库**） | `.codebuddy\memory\MEMORY.md` |
