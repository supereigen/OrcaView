# -*- coding: utf-8 -*-
"""modules.structure_editor.fragment_library —— 片段库的用户层：常用、自定义库、自定义片段与排序（纯逻辑，无 Qt）。

持久化：全部用户数据存于 ``core.settings`` 的 ``fragment_library`` 键（JSON 友好结构）；导出 / 导入库文件经
``file_output.export_json`` 写出、``json`` 读入。内置条目来自 ``fragment_catalog``（只读），用户可：
- 维护「常用」（默认取目录中的常用条目，可增删与拖动排序）；
- 新建 / 重命名 / 删除自定义库，向库中加入任意片段并拖动排序；
- 从文件或当前选区新建自定义片段（三维坐标 + 默认连接位点）；
- 拖动调整左侧库列表顺序。
"""
from __future__ import annotations

import copy
import json
import uuid
from dataclasses import dataclass
from pathlib import Path

from core import settings

from . import fragment_catalog, ring_library
from .model import Atom, Structure, covalent_radius

SETTINGS_KEY = "fragment_library"
RECENT_KEY = "fragment_recent"
FAVORITES = "favorites"
RECENT = "recent"
CUSTOM_PREFIX = "custom:"
LIB_PREFIX = "lib:"
FILE_FILTER = (
    "片段来源 (*.xyz *.trj *.mol *.sdf *.sd *.mdl *.mol2 *.pdb *.ent *.cif *.mmcif *.cml "
    "*.gjf *.com *.mae *.c3xml *.c3d *.c3t *.cc1 *.cc2 *.alc *.ct *.mcm *.msm *.smd *.sml "
    "*.mop *.mopin *.int *.gro *.vasp *.cdxml *.cdx *.smi *.smiles *.inp *.out *.molden);;所有文件 (*)"
)
LIBRARY_FILTER = "片段库文件 (*.ovfrag.json *.json)"


@dataclass(frozen=True)
class LibraryEntry:
    key: str
    name: str
    en: str
    smiles: str          # 内置条目的模板 SMILES；自定义片段为空串
    site: object         # 默认连接位点（JSON 友好：int / [atom, h] / ["ring", k]）
    custom: bool = False


@dataclass(frozen=True)
class LibraryCategory:
    key: str
    label: str
    entries: tuple[LibraryEntry, ...]
    kind: str            # recent | favorites | builtin | custom

    @property
    def editable(self) -> bool:
        """可增删条目并拖动排序（常用与自定义库）。"""
        return self.kind in (FAVORITES, "custom")


def _builtin_entry(e: fragment_catalog.FragmentEntry) -> LibraryEntry:
    return LibraryEntry(e.key, e.name, e.en, e.smiles, e.site, False)


def _mutation(fn):
    """修改操作：先读取最新持久化状态再修改，结束后立即写回（嵌套调用只在最外层读写一次），
    多个片段库窗口同时打开时各自的修改按顺序合并，不会互相覆盖。"""
    import functools

    @functools.wraps(fn)
    def wrapper(self, *args, **kwargs):
        outer = self._depth == 0
        if outer:
            self._refresh()
        self._depth += 1
        try:
            return fn(self, *args, **kwargs)
        finally:
            self._depth -= 1
            if outer and self._persistent:
                self.save()
    return wrapper


class FragmentLibrary:
    """用户片段库的内存模型；持久化模式下每次修改即时写回设置。"""

    def __init__(self, data: dict | None = None):
        self._persistent = not isinstance(data, dict)
        self._depth = 0
        raw = data if isinstance(data, dict) else settings.get(SETTINGS_KEY, {}) or {}
        self.data = self._normalized(copy.deepcopy(raw) if isinstance(raw, dict) else {})
        self._builtin = {e.key: _builtin_entry(e) for e in fragment_catalog.all_entries()}

    def _refresh(self) -> None:
        """修改前读取最新持久化状态：多个片段库窗口同时打开时，各自的修改合并而不会互相覆盖。"""
        if self._persistent:
            raw = settings.get(SETTINGS_KEY, {}) or {}
            self.data = self._normalized(copy.deepcopy(raw) if isinstance(raw, dict) else {})

    # ── 结构 ───────────────────────────────────────────────────────────
    @staticmethod
    def _normalized(d: dict) -> dict:
        d.setdefault("version", 1)
        if not isinstance(d.get("nav_order"), list):
            d["nav_order"] = []
        if d.get("favorites") is not None and not isinstance(d.get("favorites"), list):
            d["favorites"] = None
        d.setdefault("favorites", None)
        if not isinstance(d.get("libraries"), list):
            d["libraries"] = []
        if not isinstance(d.get("custom"), dict):
            d["custom"] = {}
        return d

    def save(self) -> None:
        settings.set(SETTINGS_KEY, copy.deepcopy(self.data))

    # ── 条目 ───────────────────────────────────────────────────────────
    def entry(self, key: str) -> LibraryEntry | None:
        if key in self._builtin:
            return self._builtin[key]
        item = self.data["custom"].get(key)
        if isinstance(item, dict):
            return LibraryEntry(key, str(item.get("name") or "自定义片段"), str(item.get("en") or ""),
                                "", item.get("site"), True)
        return None

    def all_entries(self) -> list[LibraryEntry]:
        out = list(self._builtin.values())
        out += [e for e in (self.entry(k) for k in self.data["custom"]) if e is not None]
        return out

    def search(self, query: str) -> list[LibraryEntry]:
        q = (query or "").strip()
        if not q:
            return []
        low = q.lower()
        return [e for e in self.all_entries()
                if low in e.name.lower() or low in e.en.lower() or (e.smiles and q in e.smiles)]

    def structure(self, key: str) -> Structure:
        """条目的三维模板（可编辑副本）。"""
        e = self.entry(key)
        if e is None:
            raise ValueError("片段不存在或已被删除。")
        if not e.custom:
            return ring_library.get_structure(e.smiles)
        item = self.data["custom"][key]
        st = Structure([Atom(str(s), float(x), float(y), float(z)) for s, x, y, z in item.get("atoms", ())])
        for i, j, order in item.get("bonds", ()):
            st.add_bond(int(i), int(j), int(order))
        for i, j in item.get("nobonds", ()):
            st.remove_bond(int(i), int(j))
        return st

    # ── 库列表 ─────────────────────────────────────────────────────────
    @_mutation
    def reset_favorites(self) -> None:
        self.data["favorites"] = None

    def favorites_keys(self) -> list[str]:
        fav = self.data.get("favorites")
        if fav is None:
            return [e.key for e in fragment_catalog.categories()[0].entries]
        return [k for k in fav if isinstance(k, str) and self.entry(k) is not None]

    def recent_keys(self) -> list[str]:
        rec = settings.get(RECENT_KEY, []) or []
        return [k for k in rec if isinstance(k, str) and self.entry(k) is not None]

    def categories(self) -> list[LibraryCategory]:
        """按用户排序返回全部库（「最近使用」恒在最前，仅在有记录时出现）。"""
        cats: dict[str, LibraryCategory] = {}
        cats[FAVORITES] = LibraryCategory(FAVORITES, "常用", self._entries(self.favorites_keys()), FAVORITES)
        for cat in fragment_catalog.categories()[1:]:
            cats[cat.key] = LibraryCategory(cat.key, cat.label, tuple(_builtin_entry(e) for e in cat.entries),
                                            "builtin")
        for lib in self.data["libraries"]:
            key = str(lib.get("key"))
            cats[key] = LibraryCategory(key, str(lib.get("label") or "自定义库"),
                                        self._entries(lib.get("entries") or []), "custom")
        order = [k for k in self.data["nav_order"] if k in cats]
        order += [k for k in cats if k not in order]
        result = [cats[k] for k in order]
        recent = self.recent_keys()
        if recent:
            result.insert(0, LibraryCategory(RECENT, "最近使用", self._entries(recent), RECENT))
        return result

    def _entries(self, keys) -> tuple[LibraryEntry, ...]:
        out = []
        seen = set()
        for k in keys:
            e = self.entry(k) if isinstance(k, str) else None
            if e is not None and k not in seen:
                seen.add(k)
                out.append(e)
        return tuple(out)

    def custom_libraries(self) -> list[tuple[str, str]]:
        return [(str(lib.get("key")), str(lib.get("label") or "自定义库")) for lib in self.data["libraries"]]

    def _lib(self, key: str) -> dict | None:
        return next((lib for lib in self.data["libraries"] if lib.get("key") == key), None)

    @_mutation
    def reorder_categories(self, keys: list[str]) -> None:
        self.data["nav_order"] = [k for k in keys if k != RECENT]

    @_mutation
    def create_library(self, label: str) -> str:
        label = (label or "").strip() or "自定义库"
        key = f"{LIB_PREFIX}{uuid.uuid4().hex[:10]}"
        self.data["libraries"].append({"key": key, "label": label, "entries": []})
        return key

    @_mutation
    def rename_library(self, key: str, label: str) -> None:
        lib = self._lib(key)
        if lib is not None and (label or "").strip():
            lib["label"] = label.strip()

    @_mutation
    def delete_library(self, key: str) -> None:
        self.data["libraries"] = [lib for lib in self.data["libraries"] if lib.get("key") != key]
        self.data["nav_order"] = [k for k in self.data["nav_order"] if k != key]

    # ── 库内条目 ───────────────────────────────────────────────────────
    def is_favorite(self, key: str) -> bool:
        return key in self.favorites_keys()

    @_mutation
    def add_to(self, cat_key: str, entry_key: str) -> bool:
        """把片段加入常用或自定义库；已存在时返回 False。"""
        if self.entry(entry_key) is None:
            return False
        if cat_key == FAVORITES:
            fav = self.favorites_keys()
            if entry_key in fav:
                return False
            self.data["favorites"] = fav + [entry_key]
            return True
        lib = self._lib(cat_key)
        if lib is None:
            return False
        entries = list(lib.get("entries") or [])
        if entry_key in entries:
            return False
        lib["entries"] = entries + [entry_key]
        return True

    @_mutation
    def remove_from(self, cat_key: str, entry_key: str) -> None:
        if cat_key == FAVORITES:
            self.data["favorites"] = [k for k in self.favorites_keys() if k != entry_key]
            return
        lib = self._lib(cat_key)
        if lib is not None:
            lib["entries"] = [k for k in lib.get("entries") or [] if k != entry_key]

    @_mutation
    def reorder_entries(self, cat_key: str, keys: list[str]) -> None:
        if cat_key == FAVORITES:
            self.data["favorites"] = [k for k in keys if self.entry(k) is not None]
            return
        lib = self._lib(cat_key)
        if lib is not None:
            lib["entries"] = [k for k in keys if self.entry(k) is not None]

    # ── 自定义片段 ─────────────────────────────────────────────────────
    @_mutation
    def add_custom(self, name: str, struct: Structure, site=None, *, en: str = "", source: str = "",
                   library: str | None = None) -> str:
        if struct is None or struct.n_atoms == 0:
            raise ValueError("片段至少需要包含一个原子。")
        key = f"{CUSTOM_PREFIX}{uuid.uuid4().hex[:12]}"
        self.data["custom"][key] = {
            "name": (name or "").strip() or "自定义片段",
            "en": en,
            "atoms": [[a.symbol, round(a.x, 5), round(a.y, 5), round(a.z, 5)] for a in struct.atoms],
            "bonds": [[b.i, b.j, int(b.order)] for b in struct.bonds()],
            # 显式断键（坐标相近但用户删除的键）需保留，否则重新载入时会按距离再次判为成键
            "nobonds": [[int(i), int(j)] for i, j, order in struct.bond_overrides() if int(order) <= 0],
            "site": site,
            "source": source,
        }
        if library:
            self._append_unique(library, key)
        return key

    @_mutation
    def rename_custom(self, key: str, name: str) -> None:
        item = self.data["custom"].get(key)
        if item is not None and (name or "").strip():
            item["name"] = name.strip()

    @_mutation
    def delete_custom(self, key: str) -> None:
        self.data["custom"].pop(key, None)
        if self.data.get("favorites") is not None:
            self.data["favorites"] = [k for k in self.data["favorites"] if k != key]
        for lib in self.data["libraries"]:
            lib["entries"] = [k for k in lib.get("entries") or [] if k != key]
        rec = [k for k in (settings.get(RECENT_KEY, []) or []) if k != key]
        settings.set(RECENT_KEY, rec)

    # ── 导出 / 导入 ────────────────────────────────────────────────────
    def export_payload(self, cat_key: str | None = None) -> dict:
        """导出指定库（或全部自定义库 + 常用）为可分享的 JSON 结构，自定义片段随库内联。"""
        libs = []
        if cat_key in (None, FAVORITES):
            libs.append({"label": "常用", "favorites": True, "entries": self.favorites_keys()})
        for key, label in self.custom_libraries():
            if cat_key is None or cat_key == key:
                libs.append({"label": label, "entries": list(self._lib(key).get("entries") or [])})
        used = {k for lib in libs for k in lib["entries"] if k.startswith(CUSTOM_PREFIX)}
        sites = settings.get("fragment_sites", {}) or {}
        custom = {}
        for k in used:
            if k not in self.data["custom"]:
                continue
            item = copy.deepcopy(self.data["custom"][k])
            if isinstance(sites, dict) and sites.get(k) is not None:
                item["site"] = sites[k]          # 导出用户在预览中设定的有效连接位点
            custom[k] = item
        return {"format": "orcaview-fragment-library", "version": 1, "libraries": libs, "custom": custom}

    def export_to(self, path: str, cat_key: str | None = None, *, target=None) -> None:
        import file_output
        res = file_output.export_json(path, self.export_payload(cat_key), overwrite=True, target=target)
        if not getattr(res, "ok", True):
            raise ValueError(getattr(res, "message", "") or "片段库导出失败。")

    @_mutation
    def import_payload(self, payload: dict) -> int:
        """合并导入：自定义片段换发新键，库名重复时自动编号；返回导入的片段条目数。"""
        if not isinstance(payload, dict) or payload.get("format") != "orcaview-fragment-library":
            raise ValueError("不是有效的片段库文件。")
        custom_in = payload.get("custom") or {}
        libs_in = payload.get("libraries") or []
        if not isinstance(custom_in, dict) or not isinstance(libs_in, list):
            raise ValueError("片段库文件结构不完整。")
        validated = {old: _validated_custom(item) for old, item in custom_in.items()}
        if any(v is None for v in validated.values()):
            raise ValueError("片段库文件包含无效的片段记录（原子或化学键数据不完整）。")
        if any(not isinstance(lib, dict) or not isinstance(lib.get("entries", []), list) for lib in libs_in):
            raise ValueError("片段库文件包含无效的库记录。")
        remap: dict[str, str] = {}
        for old_key, item in validated.items():
            new_key = f"{CUSTOM_PREFIX}{uuid.uuid4().hex[:12]}"
            self.data["custom"][new_key] = item
            remap[old_key] = new_key
        count = 0
        existing = {label for _k, label in self.custom_libraries()}
        for lib in libs_in:
            keys = [remap.get(k, k) for k in lib.get("entries") or [] if isinstance(k, str)]
            keys = [k for k in keys if self.entry(k) is not None]
            if lib.get("favorites"):
                for k in keys:
                    count += int(self._append_unique(FAVORITES, k))
                continue
            label = str(lib.get("label") or "导入的库")
            base, n = label, 2
            while label in existing:
                label = f"{base} ({n})"
                n += 1
            existing.add(label)
            key = f"{LIB_PREFIX}{uuid.uuid4().hex[:10]}"
            self.data["libraries"].append({"key": key, "label": label, "entries": []})
            for k in keys:
                count += int(self._append_unique(key, k))
        return count

    def _append_unique(self, cat_key: str, entry_key: str) -> bool:
        if cat_key == FAVORITES:
            fav = self.favorites_keys()
            if entry_key in fav:
                return False
            self.data["favorites"] = fav + [entry_key]
            return True
        lib = self._lib(cat_key)
        if lib is None or entry_key in (lib.get("entries") or []):
            return False
        lib["entries"] = list(lib.get("entries") or []) + [entry_key]
        return True

    def import_from(self, path: str) -> int:
        try:
            payload = json.loads(Path(path).read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as exc:
            raise ValueError(f"无法读取片段库文件：{exc}") from exc
        return self.import_payload(payload)


# ── 自定义片段来源 ──────────────────────────────────────────────────────
_STRUCT_2D_EXT = {".mol", ".sdf", ".sd", ".mdl", ".cdxml", ".cdx", ".smi", ".smiles"}


def structure_from_file(path: str) -> Structure:
    """从结构文件读取片段三维结构：二维格式经 2D 结构式导入生成三维构象，其余走通用结构读取。"""
    p = Path(path)
    ext = p.suffix.lower()
    if ext in _STRUCT_2D_EXT:
        from .structure2d import import_2d
        struct, _mol = import_2d(p.read_bytes(), filename=p.name)
        return struct
    from .io import load
    return load(p)


def structure_from_selection(struct: Structure, indices) -> tuple[Structure, list | None]:
    """把选中原子复制为片段；与未选原子相连的键在切断处补氢封端，并以首个封端氢作为默认连接位点。"""
    import numpy as np

    sel = sorted({int(i) for i in indices if 0 <= int(i) < struct.n_atoms})
    if not sel:
        raise ValueError("请先选中要保存为片段的原子。")
    index = {old: new for new, old in enumerate(sel)}
    frag = Structure([Atom(struct.symbol(i), *struct.atoms[i].position) for i in sel])
    for i, j, order in struct.bond_overrides():
        if int(order) <= 0 and i in index and j in index:
            frag.remove_bond(index[i], index[j])     # 保留用户显式删除的键
    cuts: list[tuple[int, int]] = []
    for b in struct.bonds():
        a_in, b_in = b.i in index, b.j in index
        if a_in and b_in:
            frag.add_bond(index[b.i], index[b.j], int(b.order))
        elif a_in or b_in:
            if int(b.order) != 1:
                raise ValueError(
                    f"选区在 {struct.symbol(b.i)}{b.i + 1}–{struct.symbol(b.j)}{b.j + 1} 处切断了多重键或芳香键，"
                    "无法以单键封端；请在单键处划分片段。")
            inner, outer = (b.i, b.j) if a_in else (b.j, b.i)
            cuts.append((inner, outer))
    site = None
    for inner, outer in cuts:
        pi = np.asarray(struct.atoms[inner].position, dtype=float)
        po = np.asarray(struct.atoms[outer].position, dtype=float)
        v = po - pi
        nv = float(np.linalg.norm(v))
        if nv < 1e-6:
            continue
        d = covalent_radius(struct.symbol(inner)) + covalent_radius("H")
        h = frag.add_atom("H", *map(float, pi + v / nv * d))
        frag.add_bond(index[inner], h, 1)
        if site is None:
            site = [index[inner], h]
    return frag, site


def _validated_custom(item) -> dict | None:
    """校验导入的自定义片段记录；无效时返回 None。"""
    if not isinstance(item, dict):
        return None
    atoms = item.get("atoms")
    if not isinstance(atoms, list) or not atoms:
        return None
    clean_atoms = []
    for rec in atoms:
        if not (isinstance(rec, (list, tuple)) and len(rec) == 4 and isinstance(rec[0], str)):
            return None
        try:
            clean_atoms.append([rec[0], float(rec[1]), float(rec[2]), float(rec[3])])
        except (TypeError, ValueError):
            return None
    n = len(clean_atoms)

    def _pairs(key, width):
        out = []
        for rec in item.get(key, []) or []:
            if not (isinstance(rec, (list, tuple)) and len(rec) == width):
                raise ValueError
            vals = [int(v) for v in rec]
            if not (0 <= vals[0] < n and 0 <= vals[1] < n and vals[0] != vals[1]):
                raise ValueError
            out.append(vals)
        return out

    try:
        bonds = _pairs("bonds", 3)
        nobonds = _pairs("nobonds", 2)
    except (TypeError, ValueError):
        return None
    return {"name": str(item.get("name") or "自定义片段"), "en": str(item.get("en") or ""),
            "atoms": clean_atoms, "bonds": bonds, "nobonds": nobonds, "site": item.get("site"),
            "source": str(item.get("source") or "")}
