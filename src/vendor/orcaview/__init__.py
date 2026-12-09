# -*- coding: utf-8 -*-
"""vendor.orcaview —— 自有共享渲染工具层（colormap / colorbar / 四元数相机…）。

任务书 3.10.7：modules 可以 import core 与 vendor；vendor 不得 import
app/modules。这里的代码是「渲染公共资产」——多个 viewer 共用，但不属于
core 三件套（文件识别/后台线程/设置存储），故单独放 vendor。
"""
