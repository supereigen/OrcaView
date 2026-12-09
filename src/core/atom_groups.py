# -*- coding: utf-8 -*-
"""core.atom_groups —— 原子群与几何冻结状态的单一事实来源（SSOT）工具函数。

约定：
- 原子群字典结构为 ``{group_name: {"atoms": list[int], "kind": str, ...}}``；
- ``kind == "geometry"`` 的群组成员即视为“已冻结原子”，在三维视图、力场优化与
  ORCA 输入文件（``%geom Constraints``）之间共享同一权威语义；
- 本模块零 UI 依赖、零跨模块 import，供 ``modules/*`` 与 ``app/*`` 统一调用。
"""
from __future__ import annotations

from copy import deepcopy
from typing import Iterable, Mapping

DEFAULT_FREEZE_GROUP = "已冻结原子"


def frozen_atom_indices(
    atom_groups: Mapping[str, Mapping] | None,
    n_atoms: int | None = None,
) -> set[int]:
    """提取所有 ``kind == 'geometry'`` 原子群中的合法冻结原子下标集合（0-based）。"""
    if not isinstance(atom_groups, Mapping):
        return set()
    out: set[int] = set()
    for group in atom_groups.values():
        if not isinstance(group, Mapping) or group.get("kind") != "geometry":
            continue
        for raw in group.get("atoms") or ():
            try:
                idx = int(raw)
            except (TypeError, ValueError):
                continue
            if idx < 0:
                continue
            if n_atoms is not None and idx >= n_atoms:
                continue
            out.add(idx)
    return out


def normalize_atom_groups(
    atom_groups: Mapping[str, Mapping] | None,
    n_atoms: int | None = None,
) -> dict[str, dict]:
    """深拷贝并规范化原子群字典（去重排序下标、剔除越界下标）。"""
    out: dict[str, dict] = {}
    if not isinstance(atom_groups, Mapping):
        return out
    for name, group in atom_groups.items():
        if not isinstance(group, Mapping):
            continue
        item = deepcopy(dict(group))
        clean: set[int] = set()
        for raw in item.get("atoms") or ():
            try:
                idx = int(raw)
            except (TypeError, ValueError):
                continue
            if idx < 0:
                continue
            if n_atoms is not None and idx >= n_atoms:
                continue
            clean.add(idx)
        item["atoms"] = sorted(clean)
        item.setdefault("kind", "selection")
        out[str(name)] = item
    return out


def freeze_atoms(
    atom_groups: Mapping[str, Mapping] | None,
    indices: Iterable[int],
    *,
    n_atoms: int | None = None,
    default_name: str = DEFAULT_FREEZE_GROUP,
) -> tuple[dict[str, dict], str, int]:
    """将指定原子加入冻结群（优先复用默认冻结群），返回 ``(新群字典, 目标群名, 新增冻结数)``。"""
    groups = normalize_atom_groups(atom_groups, n_atoms=n_atoms)
    valid = {
        int(i) for i in indices
        if int(i) >= 0 and (n_atoms is None or int(i) < n_atoms)
    }
    if not valid:
        return groups, default_name, 0

    already = frozen_atom_indices(groups, n_atoms=n_atoms)
    target_name = default_name
    if target_name in groups and groups[target_name].get("kind") != "geometry":
        # 若默认名称被用户用于非几何约束群，避免覆盖其用途，自动派生冻结群名
        suffix = 2
        while f"{default_name} {suffix}" in groups and groups[f"{default_name} {suffix}"].get("kind") != "geometry":
            suffix += 1
        target_name = f"{default_name} {suffix}"

    if target_name in groups:
        merged = set(groups[target_name].get("atoms") or ()) | valid
        groups[target_name]["atoms"] = sorted(merged)
    else:
        groups[target_name] = {"atoms": sorted(valid), "kind": "geometry"}
    added = len(valid - already)
    return groups, target_name, added


def unfreeze_atoms(
    atom_groups: Mapping[str, Mapping] | None,
    indices: Iterable[int],
    *,
    n_atoms: int | None = None,
    default_name: str = DEFAULT_FREEZE_GROUP,
) -> tuple[dict[str, dict], int]:
    """将指定原子从全部 ``kind == 'geometry'`` 冻结群中移除，返回 ``(新群字典, 解除冻结数)``。"""
    groups = normalize_atom_groups(atom_groups, n_atoms=n_atoms)
    targets = {int(i) for i in indices if int(i) >= 0}
    if not targets:
        return groups, 0

    removed_atoms: set[int] = set()
    to_delete: list[str] = []
    for name, group in groups.items():
        if group.get("kind") != "geometry":
            continue
        cur = set(group.get("atoms") or ())
        hit = cur & targets
        if not hit:
            continue
        removed_atoms.update(hit)
        rest = sorted(cur - targets)
        group["atoms"] = rest
        # 默认自动创建的冻结群清空后自动清理，避免残留空群
        if not rest and (name == default_name or name.startswith(f"{default_name} ")):
            to_delete.append(name)
    for name in to_delete:
        groups.pop(name, None)
    return groups, len(removed_atoms)


def add_atoms_to_group(
    atom_groups: Mapping[str, Mapping] | None,
    name: str,
    indices: Iterable[int],
    *,
    kind: str = "selection",
    n_atoms: int | None = None,
) -> dict[str, dict]:
    """将指定原子并入给定名称的原子群（不存在时自动创建）。"""
    groups = normalize_atom_groups(atom_groups, n_atoms=n_atoms)
    key = str(name).strip()
    if not key:
        return groups
    valid = {
        int(i) for i in indices
        if int(i) >= 0 and (n_atoms is None or int(i) < n_atoms)
    }
    if key in groups:
        groups[key]["atoms"] = sorted(set(groups[key].get("atoms") or ()) | valid)
    else:
        groups[key] = {"atoms": sorted(valid), "kind": kind}
    return groups


def remap_atom_groups(
    atom_groups: Mapping[str, Mapping] | None,
    index_map: Mapping[int, int],
    *,
    n_new: int | None = None,
) -> dict[str, dict]:
    """按 ``old_idx -> new_idx`` 映射重编号全部原子群（用于删原子、焊合、并环合并）。"""
    if not isinstance(atom_groups, Mapping):
        return {}
    out: dict[str, dict] = {}
    for name, group in atom_groups.items():
        if not isinstance(group, Mapping):
            continue
        item = deepcopy(dict(group))
        remapped: set[int] = set()
        for raw in item.get("atoms") or ():
            try:
                old = int(raw)
            except (TypeError, ValueError):
                continue
            if old not in index_map:
                continue
            new_idx = int(index_map[old])
            if new_idx < 0:
                continue
            if n_new is not None and new_idx >= n_new:
                continue
            remapped.add(new_idx)
        item["atoms"] = sorted(remapped)
        out[str(name)] = item
    return out
