#!/usr/bin/env python
"""把本地资源目录同步到 DolphinScheduler 资源中心。

用途：远端资源中心的文件没有自动上传链路，改了本地资源目录（如公共包）后用它替代人工上传。

用法:
    python -m dolphin_config.cli.sync_resources --env dev --local-dir resources/dw_python
    python -m dolphin_config.cli.sync_resources --env dev --local-dir resources/dw_python --apply
    （等价命令: dolphin-sync-resources --env dev --local-dir resources/dw_python）

语义:
    - 只同步 `.py`（跳过 `__pycache__`）；远端落点 = `<租户>/<租户>/resources/<远端目录名>/<相对路径>`。
    - 内容按 `strip()` 比对：**一致即跳过**，不一致才更新；远端没有的才创建。
    - 默认 dry-run，只有 `--apply` 才写远端。

已知限制:
    只做创建与更新，**不做远端删除** —— 本地删文件不会清理远端残留，需人工在资源中心处理。
"""

import argparse
from pathlib import Path

from dolphin_config.api.dolphin_api import DolphinSchedulerAPI
from dolphin_config.cli import add_data_dir_argument
from dolphin_config.config import paths
from dolphin_config.config.config import DOLPHIN_ENV_CONFIG
from dolphin_config.config.logger import STACK_ATTR, configure_logging, get_logger

logger = get_logger(__name__)

RESOURCE_SUFFIX = ".py"
RESOURCE_SUBDIR = "resources"
EXCLUDE_DIR_NAMES = {"__pycache__"}


def check_payload(payload, action):
    """业务 code 复查：`DolphinSchedulerAPI.request` 只保证 HTTP 层，接口失败会被当成成功。"""
    if isinstance(payload, dict) and payload.get("code") not in (0, None):
        raise RuntimeError(f"{action} 失败: {payload.get('msg') or payload}")
    return payload


def collect_local_files(local_root):
    """返回 ``{相对路径: 文件内容}``：只收 `.py`，跳过 `__pycache__`。"""
    files = {}
    for path in sorted(local_root.rglob("*" + RESOURCE_SUFFIX)):
        if any(part in EXCLUDE_DIR_NAMES for part in path.parts):
            continue
        files[path.relative_to(local_root).as_posix()] = path.read_text(encoding="utf-8")
    return files


def build_resource_tree(api, full_name=""):
    """递归拉取远端资源树，返回 ``{fullName: 条目}``（目录节点带 children 才下钻）。"""
    tree = {}
    for item in api.query_resource_list(full_name) or []:
        tree[item["fullName"]] = item
        if item.get("dirctory") and item.get("children"):
            tree.update(build_resource_tree(api, item["fullName"]))
    return tree


def ensure_remote_dir(api, remote_tree, remote_key):
    """确保远端目录存在（自顶向下逐级创建），返回目录 id；``remote_key`` 以 ``/`` 结尾。"""
    if remote_key in remote_tree:
        return remote_tree[remote_key].get("id", -1)

    parts = Path(remote_key).parts
    # parts[0] 是资源中心的租户目录，默认已存在，从第二级开始创建
    for index in range(2, len(parts) + 1):
        sub_key = "/".join(parts[:index]) + "/"
        if sub_key in remote_tree:
            continue
        parent_key = "/".join(parts[: index - 1]) + "/"
        parent_id = remote_tree.get(parent_key, {}).get("id", -1)
        logger.info(f"创建目录: {sub_key}")
        response = check_payload(api.create_resource_folder(parts[index - 1], parent_key, pid=parent_id), f"创建目录 {sub_key}")
        created = (response.get("data") or {}).copy()
        created.setdefault("id", -1)
        remote_tree[sub_key] = created
    return remote_tree.get(remote_key, {}).get("id", -1)


def sync(api, local_root, remote_dir, apply_changes):
    """把 ``local_root`` 下的 `.py` 同步到远端 ``resources/<remote_dir>``，返回 (创建, 更新, 跳过) 计数。"""
    tenant = api.tenant_code()
    local_files = collect_local_files(local_root)
    logger.info(f"│ 本地目录: {local_root}（待同步 {RESOURCE_SUFFIX} 文件 {len(local_files)} 个）")

    logger.info("│ 拉取远端资源树 ...")
    remote_tree = build_resource_tree(api)
    # 防呆：远端接口异常（token 失效 / 返回空）时若继续，会把「远端什么都没有」当成事实并全量创建
    if local_files and not remote_tree:
        raise RuntimeError("远端资源树为空而本地有待同步文件：疑似凭证 / 接口异常，拒绝按空库处理")
    remote_dirs = sum(1 for item in remote_tree.values() if item.get("dirctory"))
    logger.info(f"│ 远端资源项 {len(remote_tree)} 个（目录 {remote_dirs} / 文件 {len(remote_tree) - remote_dirs}）")

    created = 0
    updated = 0
    skipped = 0
    for relative, content in sorted(local_files.items()):
        target = "/".join([tenant, tenant, RESOURCE_SUBDIR, remote_dir, relative])
        parent_key = str(Path(target).parent).replace("\\", "/") + "/"

        if target in remote_tree:
            current = (api.view_resource(target) or {}).get("content")
            if current is not None and current.strip() == content.strip():
                skipped += 1
                continue
            if apply_changes:
                check_payload(api.update_resource_content(target, content), f"更新 {target}")
                logger.info(f"更新: {target}")
            else:
                logger.info(f"[DRY-RUN] 待更新: {target}")
            updated += 1
            continue

        if apply_changes:
            ensure_remote_dir(api, remote_tree, parent_key)
            parent_id = remote_tree.get(parent_key, {}).get("id", -1)
            path = Path(target)
            check_payload(
                api.create_resource_file(path.stem, path.suffix.lstrip("."), parent_key, content, pid=parent_id),
                f"创建文件 {target}",
            )
            logger.info(f"创建: {target}")
        else:
            logger.info(f"[DRY-RUN] 待创建: {target}")
        created += 1

    return created, updated, skipped


def main():
    """同步入口：默认 dry-run，`--apply` 才写远端。"""
    parser = argparse.ArgumentParser(description="同步本地资源目录到 DolphinScheduler 资源中心")
    parser.add_argument("--env", "-e", required=True, choices=tuple(DOLPHIN_ENV_CONFIG), help="目标环境")
    parser.add_argument("--local-dir", "-d", required=True, help="本地资源目录（只同步其中的 .py）")
    parser.add_argument("--remote-dir", default=None, help="远端资源目录名，默认取本地目录名")
    parser.add_argument(
        "--tenant-code",
        default=None,
        help="资源中心租户 code；平台多租户时必须显式指定（否则取配置，配置为空再按唯一租户自动判定）",
    )
    parser.add_argument("--apply", action="store_true", help="实际写入远端；不传则只预览")
    add_data_dir_argument(parser)

    args = parser.parse_args()
    paths.set_data_dir(args.data_dir)
    try:
        # 日志配置（级别来自配置，日志文件按环境前缀命名）；必须在 base 确定之后调用
        configure_logging(args.env)
    except Exception:
        pass
    logger.info(f"参数: {args}")

    try:
        local_root = Path(args.local_dir).resolve()
        if not local_root.is_dir():
            raise ValueError(f"本地资源目录不存在: {local_root}")
        remote_dir = args.remote_dir or local_root.name
        logger.info(f"│ 环境: {args.env}　本地目录: {local_root.name}　远端目录: {remote_dir}")

        api = DolphinSchedulerAPI.from_env(env=args.env, tenant_code=args.tenant_code)
        created, updated, skipped = sync(api, local_root, remote_dir, apply_changes=args.apply)

        logger.info(f"│ 同步完成: 创建 {created} / 更新 {updated} / 跳过 {skipped}")
        if not args.apply:
            logger.info("│ 当前是 dry-run（未写入远端）；确认无误后加 --apply 执行。")
        if created or updated:
            logger.info("│ 远端删除不在本命令范围，本地删文件需人工在资源中心处理。")
    except Exception as e:
        # 控制台只给「哪儿错了」，完整调用栈进日志文件（口径同 cli/main.py）
        logger.error(f" >>>失败<<< 执行失败: {str(e) or e.__class__.__name__}")
        logger.error("异常调用栈：", exc_info=e, extra={STACK_ATTR: True})
        # 同步失败要能被脚本 / CI 判定：与人工操作不同，这里用非零退出码（其余 CLI 的 return 语义不变）
        raise SystemExit(1)


if __name__ == "__main__":
    main()
