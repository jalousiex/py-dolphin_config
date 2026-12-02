import copy


def deep_merge_dicts(base_dict, update_dict, allow_override=True, allow_empty_override=True):
    """
    递归合并字典并返回合并后的新副本。

    Args:
        base_dict: 基础字典，优先级较低。
        update_dict: 更新字典，优先级较高。
        allow_override: 是否允许用不同类型的值覆盖已存在的值（例如用 int 覆盖 dict）。
        allow_empty_override: 是否允许用“空值” (None, [], {}) 覆盖已存在的值。
    """
    # 基准条件 1: 如果 update_dict 是空值且不允许覆盖，则返回 base_dict
    if not allow_empty_override and _is_empty_value(update_dict):
        return copy.deepcopy(base_dict)

    # 基准条件 2: 如果两者不是同为字典，则根据 allow_override 决定如何返回值，例如[]列表无法比较元素，只能整体覆盖
    if not isinstance(base_dict, dict) or not isinstance(update_dict, dict):
        return copy.deepcopy(update_dict) if allow_override else copy.deepcopy(base_dict)

    # --- 递归合并 ---
    merged = copy.deepcopy(base_dict)

    for key, value in update_dict.items():
        # 如果 key 不存在于 merged 中，则直接添加
        if key not in merged:
            merged[key] = copy.deepcopy(value)
        else:
            # 如果 key 已存在，则递归调用
            merged[key] = deep_merge_dicts(merged[key], value, allow_override, allow_empty_override)

    return merged


def _is_empty_value(value):
    """判断值是否为定义的“空值” (None, [], {})。"""
    if value is None:
        return True
    if isinstance(value, (list, dict)) and not value:
        return True
    return False
