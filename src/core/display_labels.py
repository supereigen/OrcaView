"""Localize generated captions on demand. User names and file identifiers are opaque."""

from __future__ import annotations

import re
from functools import lru_cache

from .i18n import get_language, tr


def _names(lang):
    return (
        tr("配体", _lang=lang),
        tr("桥联配体", _lang=lang),
        tr("金属配位氢", _lang=lang),
        tr("配位卤素", _lang=lang),
        tr("独立分子", _lang=lang),
        tr("拓扑相似", _lang=lang),
        tr("配位中心", _lang=lang),
        tr("中心", _lang=lang),
        tr("四面体", _lang=lang),
        tr("三角双锥", _lang=lang),
        tr("四方锥", _lang=lang),
        tr("八面体", _lang=lang),
        tr("三角棱柱", _lang=lang),
        tr("五角双锥", _lang=lang),
        tr("立方体", _lang=lang),
        tr("二十面体", _lang=lang),
        tr("立方八面体", _lang=lang),
        tr("十二面体", _lang=lang),
        tr("面上加帽", _lang=lang),
        tr("加帽四面体", _lang=lang),
        tr("环状骨架", _lang=lang),
        tr("外围金属", _lang=lang),
        tr("待确认", _lang=lang),
        tr("周期网络", _lang=lang),
        tr("共面", _lang=lang),
        tr("共顶点", _lang=lang),
        tr("共棱", _lang=lang),
        tr("外表面", _lang=lang),
        tr("内腔表面", _lang=lang),
        tr("内部", _lang=lang),
        tr("活动原子", _lang=lang),
        tr("冻结原子", _lang=lang),
        tr("手工调整", _lang=lang),
        tr("电荷布居", _lang=lang),
        tr("自旋布居", _lang=lang),
        tr("配位数", _lang=lang),
        tr("到中心距离", _lang=lang),
        tr("到轴距离", _lang=lang),
        tr("到平面距离", _lang=lang),
        tr("有符号平面距离", _lang=lang),
        tr("优化位移", _lang=lang),
        tr("振动幅度", _lang=lang),
        tr("梯度", _lang=lang),
        tr("力", _lang=lang),
        tr("模长", _lang=lang),
        tr("相对值", _lang=lang),
        tr("无数据", _lang=lang),
        tr("局部覆盖", _lang=lang),
        tr("临时属性", _lang=lang),
        tr("元素配色", _lang=lang),
        tr("元素", _lang=lang),
        tr("依据已有连接，缺少显式键时按距离推断。", _lang=lang),
        tr("没有可确认的分组。可从选区建组。", _lang=lang),
        tr("请选择分析范围。", _lang=lang),
    )


def _patterns(lang):
    return (
        tr("第 {n} 配位层", _lang=lang),
        tr("第 {n} 层", _lang=lang),
        tr("相似结构 {n}", _lang=lang),
        tr("片段 {n}", _lang=lang),
        tr("顶点 {n}", _lang=lang),
        tr("预览 {n} 组 · 新增或变化 {changed} 组", _lang=lang),
        tr("无数据 {n}", _lang=lang),
        tr("截断 {n}", _lang=lang),
    )


@lru_cache(maxsize=2)
def _catalog(lang):
    opposite = "zh_CN" if lang == "en_US" else "en_US"
    plain = dict(zip(_names(opposite), _names(lang)))
    patterns = []
    for source, translation in zip(_patterns(opposite), _patterns(lang)):
        marker = (
            re.escape(source)
            .replace(r"\{n\}", r"(?P<n>\d+)")
            .replace(r"\{changed\}", r"(?P<changed>\d+)")
        )
        patterns.append((re.compile(marker), translation))
    words = "|".join(re.escape(k) for k in sorted(plain, key=len, reverse=True))
    boundary = (
        r"(?<![a-zA-Z])(?:" + words + r")(?![a-zA-Z])"
        if opposite == "en_US"
        else "(?:" + words + ")"
    )
    return plain, re.compile(boundary), patterns


def generated(text, lang=None):
    if not text:
        return ""
    plain, words, patterns = _catalog(lang or get_language())
    for pattern, template in patterns:
        text = pattern.sub(lambda m: template.format(**m.groupdict()), text)
    return words.sub(lambda m: plain[m[0]], text)


def title(group, lang=None):
    if group.get("custom_name") or group["source"] in (
        "custom",
        "reference",
        "residue",
        "molecule",
    ):
        return group["name"]
    return generated(group["name"], lang)
