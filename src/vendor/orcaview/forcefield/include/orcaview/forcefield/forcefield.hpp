// ORCA View v2 — 力场优化器（总入口）
//
// 用法：
//   #include <orcaview/forcefield/forcefield.hpp>
//   using namespace ov::ff;
//   OptimizeResult r = optimize(mol, options);
//
// 依赖仅标准库（C++20），可并入静态 Qt6 构建（纯头文件，零链接负担）。
#pragma once

#include "elements.hpp"
#include "lbfgs.hpp"
#include "molecule.hpp"
#include "optimizer.hpp"
#include "uff.hpp"
