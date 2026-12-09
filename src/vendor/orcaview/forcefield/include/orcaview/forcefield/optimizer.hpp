// ORCA View v2 — 力场优化器
// optimizer.hpp —— 顶层 API：optimize(molecule, options) -> 优化结果
//
// 语义对齐旧版 RDKit 力场优化的核心行为：
//   - fixed_atoms 为空 → 全分子优化；
//   - 给出 fixed_atoms → 只移动其余原子（等价 RDKit AddFixedPoint 钉住固定原子）。
#pragma once

#include "lbfgs.hpp"
#include "molecule.hpp"
#include "uff.hpp"

namespace ov::ff {

struct OptimizeOptions {
    int max_iterations = 800;
    double grad_tol = 1e-4;                       // kcal/mol/Å
    double restraint_k = 0.0;                     // 位置约束 kcal/mol/Å²；>0 让优化保持局部（结构编辑器推荐，防止大分子构型漂移）
    std::vector<int> fixed_atoms;                 // 空 = 全分子优化
    UffForceField::Parameters uff;
    Lbfgs::Options lbfgs;
};

struct OptimizeResult {
    Molecule molecule;      // 优化后分子（含优化后坐标）
    double energy = 0.0;    // kcal/mol
    double rms_gradient = 0.0;
    double max_gradient = 0.0;
    int iterations = 0;
    bool converged = false;
    std::string message;
};

// 优化（返回新分子，不修改入参）。
inline OptimizeResult optimize(const Molecule& mol, const OptimizeOptions& opt = {}) {
    const int n = static_cast<int>(mol.atoms.size());

    // 可动原子列表
    std::vector<int> free_atoms;
    if (opt.fixed_atoms.empty()) {
        free_atoms.resize(n);
        for (int i = 0; i < n; ++i) free_atoms[i] = i;
    } else {
        std::vector<bool> fixed(n, false);
        for (int i : opt.fixed_atoms) if (i >= 0 && i < n) fixed[i] = true;
        for (int i = 0; i < n; ++i) if (!fixed[i]) free_atoms.push_back(i);
    }
    const int nf = static_cast<int>(free_atoms.size());

    // 全量坐标（固定原子保持原始位置）
    std::vector<double> full(3 * n);
    for (int i = 0; i < n; ++i) { full[3 * i] = mol.atoms[i].pos.x; full[3 * i + 1] = mol.atoms[i].pos.y; full[3 * i + 2] = mol.atoms[i].pos.z; }

    // 缩减变量（只含可动原子）
    std::vector<double> x(3 * nf);
    for (int k = 0; k < nf; ++k) { const int a = free_atoms[k]; x[3 * k] = full[3 * a]; x[3 * k + 1] = full[3 * a + 1]; x[3 * k + 2] = full[3 * a + 2]; }

    UffForceField ff(mol, opt.uff);
    std::vector<double> gfull(3 * n);
    std::vector<double> fc(3 * n);
    const std::vector<double> x0 = x;   // 初始坐标（供位置约束参考）

    auto fg = [&](const double* xv, double* e, double* gv) {
        fc = full;   // 固定原子恒为原始位置
        for (int k = 0; k < nf; ++k) { const int a = free_atoms[k]; fc[3 * a] = xv[3 * k]; fc[3 * a + 1] = xv[3 * k + 1]; fc[3 * a + 2] = xv[3 * k + 2]; }
        ff.set_positions(fc.data());
        double en = ff.energy_and_gradient(gfull.data());
        for (int k = 0; k < nf; ++k) { const int a = free_atoms[k]; gv[3 * k] = gfull[3 * a]; gv[3 * k + 1] = gfull[3 * a + 1]; gv[3 * k + 2] = gfull[3 * a + 2]; }
        // 位置约束（谐波弹簧拉住初始坐标，保持局部优化）
        if (opt.restraint_k > 0.0) {
            for (int k = 0; k < nf; ++k) {
                for (int c = 0; c < 3; ++c) {
                    const double dx = xv[3 * k + c] - x0[3 * k + c];
                    en += 0.5 * opt.restraint_k * dx * dx;
                    gv[3 * k + c] += opt.restraint_k * dx;
                }
            }
        }
        *e = en;
    };

    Lbfgs lbfgs;
    Lbfgs::Options lo = opt.lbfgs;
    lo.gtol = opt.grad_tol;
    lo.max_iterations = opt.max_iterations;
    const Lbfgs::Result r = lbfgs.minimize(fg, x, lo);

    // 回写坐标
    fc = full;
    for (int k = 0; k < nf; ++k) { const int a = free_atoms[k]; fc[3 * a] = x[3 * k]; fc[3 * a + 1] = x[3 * k + 1]; fc[3 * a + 2] = x[3 * k + 2]; }

    OptimizeResult out;
    out.molecule = mol;
    for (int i = 0; i < n; ++i) out.molecule.atoms[i].pos = {fc[3 * i], fc[3 * i + 1], fc[3 * i + 2]};
    out.energy = r.energy;
    out.rms_gradient = r.rms_grad;
    out.max_gradient = r.max_grad;
    out.iterations = r.iterations;
    out.converged = r.converged;
    out.message = r.converged ? "converged" : (r.iterations >= opt.max_iterations ? "max_iterations" : "line_search_failed");
    return out;
}

} // namespace ov::ff
