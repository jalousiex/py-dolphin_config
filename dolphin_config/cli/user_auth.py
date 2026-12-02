import argparse

from dolphin_config.api.dolphin_api import DolphinSchedulerAPI
from dolphin_config.cli import add_data_dir_argument
from dolphin_config.config import paths
from dolphin_config.config.logger import configure_logging, get_logger, print_sensitive
from dolphin_config.config.settings import get_setting, settings_path

# 模块级只取 logger 对象、不做 I/O：日志文件由 main() 在 base 确定后经 configure_logging 挂上
# （否则连 `--help` 都会在 base 下创建 logs/，见 .claude/plan/status.md §3.5 第 20 条）
logger = get_logger(__name__)


def _default_user_password() -> str:
    """创建用户的默认初始密码（配置项 ``default_user_password``）。

    缺值时抛带指引的 ValueError；真实密码只写在**工作区配置**里（硬约束 C9），
    用到后会打印到控制台、但不写日志（见 `print_sensitive`）。
    """
    password = get_setting("default_user_password")
    if not password:
        raise ValueError(
            "缺少新用户初始密码：请用 --password 指定（逗号分隔、与用户名一一对应），"
            "或在配置文件里设置 default_user_password 后重试。\n"
            f"配置文件：{settings_path()}"
        )
    return password


def _split_list(raw: str) -> list[str]:
    """按逗号拆分并去除首尾空白，跳过空项。"""
    return [item.strip() for item in raw.split(",") if item.strip()]


def _process_env(env, usernames, projects, datasources, args):
    """在单个环境中执行用户创建与授权。"""
    with DolphinSchedulerAPI.from_env(env=env) as api:
        user_map = api.query_user_map()

        # 1. 确保用户存在，--create 模式下不存在则自动创建
        users = {}
        tenant_id = None
        passwords = _split_list(args.password)
        for index, username in enumerate(usernames):
            if username in user_map:
                users[username] = str(user_map[username])
                continue
            if not args.create:
                logger.error(f"用户 '{username}' 不存在（追加 --create 可自动创建）")
                continue
            if tenant_id is None:
                # 租户 code 未配置时由接口自动解析（唯一租户），见 DolphinSchedulerAPI.tenant_id
                tenant_id = api.tenant_id()
            password = passwords[index] if index < len(passwords) else _default_user_password()
            logger.info(f"创建用户 '{username}'")
            resp = api.create_user(
                username, password, f"{username}{get_setting('user_email_domain')}", tenant_id=tenant_id
            )
            if not resp.get("success"):
                logger.error(f"创建用户 '{username}' 失败: {resp}")
                continue
            # 初始密码只打控制台、不写日志文件：给操作人看，又不留明文日志
            print_sensitive(f"  用户 '{username}' 初始密码：{password}（仅控制台显示，未写入日志）")
            user_map = api.query_user_map()
            users[username] = str(user_map.get(username, ""))

        if not users:
            logger.warning("无可用用户，跳过后续授权")
            return

        # 2. 解析授权目标名称 → ID
        project_map = api.query_project(value_key="id")
        grant_projects = {}
        for pj in projects:
            if pj in project_map:
                grant_projects[pj] = str(project_map[pj])
            else:
                logger.error(f"项目 '{pj}' 不存在")

        datasource_map = api.query_datasource_map()
        grant_datasources = {}
        for ds in datasources:
            if ds in datasource_map:
                grant_datasources[ds] = str(datasource_map[ds])
            else:
                logger.error(f"数据源 '{ds}' 不存在")

        # 3. 授权并展示当前权限（输出格式可直接复制作 -p / -d 参数）
        project_id_to_name = {v: k for k, v in project_map.items()}
        datasource_id_to_name = {v: k for k, v in datasource_map.items()}

        logger.info(f"待处理用户: {users}")
        for username, user_id in users.items():
            if not user_id:
                continue
            if grant_projects:
                logger.info(f"== 授权用户 '{username}' 项目: {list(grant_projects.keys())}")
                resp = api.grant_project(user_id, ",".join(grant_projects.values()))
                if not resp.get("success"):
                    logger.error(f"用户 '{username}' 项目授权失败: {resp}")
            if grant_datasources:
                logger.info(f"== 授权用户 '{username}' 数据源: {list(grant_datasources.keys())}")
                resp = api.grant_datasource(user_id, ",".join(grant_datasources.values()))
                if not resp.get("success"):
                    logger.error(f"用户 '{username}' 数据源授权失败: {resp}")

            authed_p = api.get_authed_project(int(user_id))
            authed_p_names = [project_id_to_name.get(int(i), str(i)) for i in authed_p]
            authed_d = api.get_authed_datasource(int(user_id))
            authed_d_names = [datasource_id_to_name.get(int(i), str(i)) for i in authed_d]
            logger.info(
                f"用户 '{username}' 当前权限:\n"
                f"  项目  : {','.join(authed_p_names)}\n"
                f"  数据源: {','.join(authed_d_names)}"
            )


def main():
    parser = argparse.ArgumentParser(description="DolphinScheduler 用户管理工具（创建 / 授权）")
    parser.add_argument("--env", "-e", type=str, required=True, help="环境列表，逗号分隔 (dev,tst,uat,prod)")
    parser.add_argument("--usernames", "-u", type=str, required=True, help="用户名列表，逗号分隔")
    parser.add_argument("--projects", "-p", type=str, default="", help="项目列表，逗号分隔")
    parser.add_argument("--datasources", "-d", type=str, default="", help="数据源列表，逗号分隔")
    parser.add_argument("--create", action="store_true", help="创建模式：用户不存在时自动创建")
    parser.add_argument(
        "--password", type=str, default="", help="创建模式的密码列表，逗号分隔且与用户名一一对应；缺省取配置项 default_user_password"
    )
    add_data_dir_argument(parser)

    args = parser.parse_args()
    paths.set_data_dir(args.data_dir)
    configure_logging("userAuth")

    usernames = _split_list(args.usernames)
    projects = _split_list(args.projects)
    datasources = _split_list(args.datasources)

    for env in _split_list(args.env):
        logger.info("┌" + "─" * 48)
        logger.info(f"│ 处理环境: {env}")
        logger.info("└" + "─" * 48)
        try:
            _process_env(env, usernames, projects, datasources, args)
        except Exception as e:
            logger.error(f"环境 [{env}] 处理失败: {str(e)}")


if __name__ == "__main__":
    # 用法示例:
    # 多环境批量授权: dolphin-user-auth -e "dev,tst" -u "zhangsan,lisi" -p "example-project" -d "example_ds_1,example_ds_2"
    # 创建并授权:     dolphin-user-auth -e dev -u "zhangsan,lisi" -p "example-project" --create --password "密码1,密码2"
    main()
