#!/usr/bin/env python
"""把平台侧的三张映射表导出成 JSON，供人工核对 / 存档。

用途：`datasource_map`（数据源名 → id）/ `environment_map`（环境名 → code）/ `user_map`（用户名 → id）
三张表由平台维护、随时可能变，本包**不再把它们缓存到磁盘**（S31 起，见 `api/dolphin_api.py` 的 MAP_KEYS）。
需要看「平台现在有哪些值」时跑本命令导出一份即可。

用法:
    python -m dolphin_config.cli.export_maps --env dev
    （等价命令: dolphin-export-maps --env dev）

落点:
    <运行根>/output/maps/<env>/<map_key>.json（可用 --output-dir 换根目录）。

边界:
    **只读导出**：不写远端、不改本地配置，也不影响 `${api.get_map_code(...)}` 的取值（那是每次运行实时查的）。
"""

import argparse
import json
from pathlib import Path

from dolphin_config.api.dolphin_api import MAP_KEYS, DolphinSchedulerAPI
from dolphin_config.cli import add_data_dir_argument
from dolphin_config.config import paths
from dolphin_config.config.config import DOLPHIN_ENV_CONFIG
from dolphin_config.config.logger import STACK_ATTR, configure_logging, get_logger
from dolphin_config.config.settings import get_path

logger = get_logger(__name__)

#: 导出根下的子目录名（与 `dolphin-backup-workflows` 的 `scheduler/` 平级，互不混放）
OUTPUT_SUBDIR = "maps"


def export_maps(api, env, output_root):
    """查询三张映射表并落到 ``<output_root>/maps/<env>/<map_key>.json``，返回 ``{map_key: 条数}``。

    只依赖 ``api`` 提供 ``query_<map_key>()``（契约见 ``MAP_KEYS``），
    因此可用桩对象验证落盘行为，而不必连真实平台。
    """
    counts = {}
    for map_key in MAP_KEYS:
        mapping = getattr(api, f"query_{map_key}")() or {}
        counts[map_key] = len(mapping)

        target = Path(output_root) / OUTPUT_SUBDIR / env / f"{map_key}.json"
        # mkdir 放在真正要写的那一刻（约束 C8）
        target.parent.mkdir(parents=True, exist_ok=True)
        with open(target, "w", encoding="utf-8") as file:
            json.dump(mapping, file, ensure_ascii=False, indent=4)

        if mapping:
            logger.info(f"│ {map_key}: {len(mapping)} 条 -> {target}")
        else:
            # 空表照写：文件本身是「接口返回空」的证据，缺文件会与「没跑过」混淆
            logger.warning(f"│ {map_key}: 接口返回空，已写出空表 -> {target}")
    return counts


def main():
    """导出入口：三张映射表一次导出，落运行根 output/。"""
    parser = argparse.ArgumentParser(description="导出平台侧映射表（数据源 / 环境 / 用户）")
    parser.add_argument("--env", "-e", required=True, choices=tuple(DOLPHIN_ENV_CONFIG), help="目标环境")
    parser.add_argument("--output-dir", default=None, help="导出根目录；缺省为运行根下的 output/")
    add_data_dir_argument(parser)

    args = parser.parse_args()
    paths.set_data_dir(args.data_dir)
    output_root = Path(args.output_dir).resolve() if args.output_dir else get_path("output_dir")

    configure_logging(args.env)
    logger.info(f"参数: {args}")
    logger.info(f"导出目录: {output_root}")

    try:
        api = DolphinSchedulerAPI.from_env(env=args.env)
        counts = export_maps(api, args.env, output_root)
        logger.info("│ 导出完成: " + " / ".join(f"{map_key} {count} 条" for map_key, count in counts.items()))
    except Exception as e:
        # 控制台只给「哪儿错了」，完整调用栈进日志文件（口径同 cli/sync_resources.py）
        logger.error(f" >>>失败<<< 执行失败: {str(e) or e.__class__.__name__}")
        logger.error("异常调用栈：", exc_info=e, extra={STACK_ATTR: True})
        # 导出失败要能被脚本 / CI 判定：与人工核对不同，这里用非零退出码
        raise SystemExit(1)


if __name__ == "__main__":
    main()
