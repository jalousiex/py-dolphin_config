# py-dolphin_config — DolphinScheduler YAML CLI

通过 YAML 配置批量创建和更新 DolphinScheduler 项目、工作流与任务，并提供工作流备份、用户授权、资源同步、映射导出等命令。

> **执行前请确认环境。** `dolphin-config` 不带 `--env` 时只打印待处理配置；指定 `--env` 会调用对应平台。
> 用户授权、任务清理和资源同步可能修改远端；资源同步默认预览，只有加 `--apply` 才写入。
> 删除类操作（`operation: 删除`、`dolphin-delete-task-no-wf`）属受限操作，使用前核对配置和目标环境。

---

## 核心组成

- [dolphin_config/api](/dolphin_config/api)：DolphinScheduler API 封装和项目、工作流、任务模型。
- [dolphin_config/cli](/dolphin_config/cli)：七个命令行入口。
- [dolphin_config/config](/dolphin_config/config)：配置加载、运行路径解析和随包模板（包内副本是模板唯一真身）。
- [scripts/build_package.py](/scripts/build_package.py)：wheel 构建、内容断言及可选离线依赖包。
- [git_example](/git_example)：示例代码根和示例变更配置。

---

## 快速开始

### 1. 环境准备

要求 Python 3.9+，依赖只用标准库 + `requests` + `PyYAML`。开发本仓库统一使用 `uv`：

```powershell
uv sync --frozen
uv run python -m dolphin_config --help
```

安装方式按使用场景选择：

| 场景 | 安装方式 |
|---|---|
| 日常终端，任意目录使用命令 | 发版后从 PyPI 安装：`uv tool install dolphin-config`；或构建 wheel 后 `uv tool install --force <wheel>`，详见「构建与安装」 |
| 另一个项目的虚拟环境 | 在该环境中运行 `uv pip install -e "<本仓目录>"` |
| 本仓库开发 | `uv sync --frozen` |

安装后可运行 `dolphin-config --help`。各命令也支持 `python -m` 调用，模块对应关系见下方命令表。

> `uv.lock` 钉在公共 PyPI（仓库级 `uv.toml`）。本机若配置了其他镜像，重锁时用
> `uv lock --config-file uv.toml` 跳过用户级配置，避免锁内 URL 随本机源漂移。

### 2. 凭据与平台地址

凭据和平台地址**只走环境变量**（硬约束 C9：`settings.json` 不放 token 与平台地址），由 shell / IDE 注入。环境名使用大写后缀 `DEV`、`TST`、`UAT`、`PROD`：

```powershell
$env:DW_dolphin_url_DEV = 'https://<平台主机>/dolphinscheduler'
$env:DW_dolphin_token_DEV = '<平台生成的 token>'
# 多环境一次注入：JSON 对象或分号分隔的键值对
$env:DW_dolphin_url_LIST = 'dev=https://<开发主机>/dolphinscheduler;tst=https://<测试主机>/dolphinscheduler'
$env:DW_dolphin_token_LIST = 'dev=<开发 token>;tst=<测试 token>'
```

取值顺序为 `_LIST` 对应环境段 → `_{ENV}`；无后缀的 `DW_dolphin_url` / `DW_dolphin_token` 仅作为 `prod` 的兼容回退，不用于其他环境。缺少必需值时，实际调用接口的命令会报错并给出配置指引（不交互、不落盘）。

### 3. 运行示例

```powershell
# 主命令：不带 -e 只打印待处理配置，指定 -e 后才会调用平台
dolphin-config -r git_example
dolphin-config -r git_example -e dev

# 资源同步默认只预览；确认差异后再加 --apply 写入远端
dolphin-sync-resources -e dev -d <本地资源目录>
dolphin-sync-resources -e dev -d <本地资源目录> --apply

# 用户授权；多个用户名、环境用逗号分隔
dolphin-user-auth -e "dev,tst" -u "<用户1>,<用户2>" -p "<项目名>"

# 检查重复依赖；实际清理前先使用 dry-run
dolphin-clean-task-dup-deps -e dev -p "<项目名>" --dry-run

# 导出平台映射表到运行根 output/
dolphin-export-maps -e dev
```

---

## 配置

普通配置由包内默认值（`dolphin_config/config/settings.py` 的 `SETTINGS_DEFAULTS`）和运行根下的 `settings.json` 组成，**只允许这两层**；环境变量只用于平台地址和凭证，业务代码不散落 `os.getenv`。不要把 token、平台地址或真实密码提交到仓库。

### `settings.json`

文件可选；不存在时使用默认值。放在当前运行根，JSON 格式错误会明确报错，未知键给出警告；空字符串和 `null` 视为未配置。示例不含凭证：

```json
{
    "git_root": "",
    "change_dir": "变更管理",
    "tenant_code": "",
    "user_email_domain": "@example.invalid",
    "sql_datasource_map_key": "",
    "sql_task_path": "",
    "log_level": "INFO",
    "paths": {}
}
```

| 配置项 | 默认值 | 用途 |
|---|---|---|
| `git_root` | `""` | 代码根目录；未设置时用 `--git-root` / `-r` 指定 |
| `change_dir` | `变更管理` | 代码根目录下的变更配置目录 |
| `tenant_code` | `""` | 多租户平台可指定租户；留空时尝试按唯一租户自动判定 |
| `default_user_password` | `""` | 创建用户时使用的默认密码；为空时需显式提供 `--password` |
| `user_email_domain` | `@example.invalid` | 新用户邮箱域名占位值 |
| `sql_datasource_map_key` | `""` | SQL 任务默认数据源在 `datasource_map` 里的键名（如 `DW_doris_RW-dwetl`）；留空时 SQL 任务须在 YAML 显式配置 |
| `sql_task_path` | `""` | SQL 任务默认 `@` 文件引用路径（支持 `${name}` 等占位符）；留空时 SQL 任务须在 YAML 显式配置 |
| `log_level` | `INFO` | 日志级别 |
| `paths` | `{}` | 覆盖运行根中的目录；支持 `logs_dir`、`template_dir`、`output_dir` |

> **提示（SQL 任务默认值已移出包内）**：包不再内置默认数据源与脚本路径（不含实例化内容）。
> 用到 SQL 任务时请在 `settings.json` 配置 `sql_datasource_map_key` / `sql_task_path`（合并优先级
> 模板 < 配置 < YAML 显式值，YAML 仍可逐任务覆盖），或直接在 YAML 里写 `taskParams.datasource` /
> `taskParams.sql`。两者都缺时，执行（带 `--env`）会在任务处理时报错给指引；纯打印不受影响。

### 租户

资源接口和 `dolphin-user-auth --create` 需要租户 code。优先使用配置项 `tenant_code`；未设置时平台只有一个租户则自动判定，多个租户无法确定时会报错并列出候选值。

---

## 命令

| 命令 | 等价的模块调用 | 用途 |
|---|---|---|
| `dolphin-config` | `python -m dolphin_config` | 按 YAML 创建 / 更新调度对象 |
| `dolphin-backup-workflows` | `python -m dolphin_config.cli.backup_workflows` | 导出工作流配置 |
| `dolphin-delete-task-no-wf` | `python -m dolphin_config.cli.delete_task_no_wf` | 删除未关联工作流的任务 |
| `dolphin-clean-task-dup-deps` | `python -m dolphin_config.cli.clean_task_dup_deps` | 检查或清理工作流重复依赖 |
| `dolphin-user-auth` | `python -m dolphin_config.cli.user_auth` | 批量创建用户及授权 |
| `dolphin-sync-resources` | `python -m dolphin_config.cli.sync_resources` | 同步本地 Python 资源到资源中心 |
| `dolphin-export-maps` | `python -m dolphin_config.cli.export_maps` | 导出数据源、环境和用户映射表 |

完整参数以对应命令的 `--help` 为准。所有命令都支持 `--data-dir`，用于临时指定运行根。

### 主命令

```powershell
dolphin-config --help
dolphin-config -r git_example                 # 只打印待处理配置
dolphin-config -r git_example -e dev          # 指定环境后会调用平台
```

- `--git-root` / `-r`：代码根目录；未指定时读取 `git_root`。用于解析 `@` 文件引用。
- `--config` / `-c`：YAML 文件或目录；未指定时按项目约定查找变更配置。
- `--env` / `-e`：执行环境；省略时只打印配置，不调用平台。
- `--force-update` / `-f`：强制更新；按工具规则处理新增 / 更新操作，工作流更新会先下线再上线。

### YAML 行为

- 配置结构为 `projects` / `workflows` / `tasks`；合并优先级为**模板 < 配置默认值 < YAML 显式值**。
- `name` 等字段区分大小写。任务依赖通过 `childNameCodeMap` + `upstreamTasks` 中的同工作流任务名称解析。
- `name` 列表可复用其余参数，为每个名称展开配置。
- `@` 文件引用以代码根目录解析；`${...}` 占位符可递归用于字符串、字典和列表。
- `${api.get_map_code('map_key', 'name')}` 可查询 `datasource_map`、`environment_map`、`user_map`。映射在运行时从平台获取，只缓存在当前 API 实例内存中、不落盘；需要保存快照时使用 `dolphin-export-maps`。
- `operation` 支持 `新增`、`更新`、`删除`、`禁用`。删除属于受限操作，执行前应核对配置和目标环境。

### 受限与高风险操作

- `dolphin-delete-task-no-wf` 会删除平台任务；使用前确认目标项目和环境。
- `dolphin-user-auth --create` 会创建用户；未提供 `--password` 时读取 `default_user_password`。
- 资源同步只处理 `.py` 文件（跳过 `__pycache__`），只创建或更新远端文件，不删除远端内容；远端资源树为空而本地有待同步文件时会中止。

---

## 运行数据与日志

配置、日志、模板覆盖和导出结果都位于运行根。运行根按以下优先级解析（唯一解析点在 `dolphin_config/config/paths.py`）：

| 优先级 | 来源 | 默认位置 |
|---:|---|---|
| 1（最高） | `--data-dir <路径>` | 指定目录 |
| 2 | 当前工作目录中的 `dolphin.json` | `<工作目录>\.dolphin\`；指针可用 `data_dir` 指定其他位置 |
| 3 | 用户目录 | `~/.dolphin-scheduler/` |

运行根可放置 `settings.json`；`logs/`、`template/` 和 `output/` 按需使用。模板先读取运行根 `template/` 中的同名文件，缺失时回退到随包模板。目录位置可用 `settings.json` 的 `paths` 项覆盖；相对路径按运行根解析。

查看当前运行根：

```powershell
python -c "from dolphin_config.config import paths; print(paths.describe())"
```

`dolphin-backup-workflows` 默认导出到 `output/scheduler/`，`dolphin-export-maps` 默认导出到 `output/maps/`；均可通过 `--output-dir` 改变导出根目录。

实际执行时日志写入控制台和运行根 `logs/`；纯打印模式不写日志文件。发生错误时，控制台显示原因，完整调用栈写入日志；执行结束会汇总成功、警告或错误。

---

## 常见问题

| 情况 | 处理 |
|---|---|
| 缺少 `api_url` 或 `token` | 按环境设置 `DW_dolphin_url_{ENV}` 和 `DW_dolphin_token_{ENV}` |
| 未指定代码根目录 | 使用 `-r`，或在 `settings.json` 设置 `git_root` |
| 创建用户时缺少密码 | 显式传 `--password`，或在 `settings.json` 配置 `default_user_password` |
| 多租户环境无法自动确定租户 | 在 `settings.json` 设置 `tenant_code`；资源同步也可使用 `--tenant-code` |
| `settings.json` / `dolphin.json` 解析失败 | 检查报错中给出的文件路径和 JSON 格式 |
| `@` 文件引用读取失败 | 检查 `--git-root` 和被引用文件路径 |
| 映射查询失败 | 检查目标环境的地址和 token；可用 `dolphin-export-maps` 导出并核对平台映射 |

---

## 构建与安装

构建 wheel 并运行包内容断言（断言检查包文件、模板、命令入口，并排除运行数据和字节码）：

```powershell
python scripts\build_package.py
```

可选参数指定版本号，例如 `python scripts\build_package.py 0.1.1`。构建结果位于 `scripts\output\wheels\wheelhouse\`。

在本仓库根目录构建后，可用以下命令进行机器级安装：

```powershell
uv tool install --force "scripts\output\wheels\wheelhouse\dolphin-config-<版本>\dolphin_config-<版本>-py3-none-any.whl"
dolphin-config --help
```

项目级可编辑安装需在目标项目自己的虚拟环境中执行：

```powershell
uv pip install -e "<本仓目录>"
```

离线依赖包可通过 `python scripts\build_package.py --with-deps` 生成。该选项使用 `pip download` 下载当前平台适用的 wheel；跨平台分发时需另行指定目标平台参数。安装 wheel 时，`uv` 使用自身的索引配置，不读取 pip 配置。

---

## 开发约定与 AI 协同

- **开发约定与硬约束**：包结构、配置分层、高风险路径等约束见 [AGENTS.md](/AGENTS.md)（C2–C11 硬约束违反即为错误方案）。
- **阶段推进协议**：见 [.claude/rules/stage-protocol-阶段推进协议.md](/.claude/rules/stage-protocol-阶段推进协议.md)；本机阶段计划与断点卡在 `.claude/plan/`（不入库）。
- **本组织专属值**（平台地址、常用资源名）：不进仓库；各使用方用环境变量 / 本地 `settings.json` 注入。
- 改了默认参数 / 模板 / CLI 说明，须同步更新本 README。
