"""命令行入口。

每个模块都提供 ``main()`` 并保留 ``if __name__ == "__main__":``，
因此既可由 ``[project.scripts]`` 生成的命令调用，也可用 ``python -m dolphin_config.cli.<模块>`` 调用。
模块与命令的对应关系见 ``README.md``。
"""


def add_data_dir_argument(parser) -> None:
    """给子命令加统一的 ``--data-dir``（运行根覆盖；解析规则见 ``config/paths.py``）。

    各入口共用一份定义，避免帮助文案与默认值在每个入口各写一遍、各写不一样。
    调用方在 ``parse_args()`` 之后必须紧跟 ``paths.set_data_dir(args.data_dir)`` ——
    base 一旦确定就不该再变（它决定配置、缓存、日志、模板、产出的落点）。
    """
    parser.add_argument(
        "--data-dir",
        type=str,
        default=None,
        help="运行根目录（配置/缓存/日志/模板/产出），优先于工作区指针与用户目录",
    )
