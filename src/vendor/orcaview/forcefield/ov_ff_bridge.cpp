// ORCA View — C ABI 桥接层：将自研纯 C++20 力场引擎 (ov::ff) 编译为轻量动态库 ov_ff.dll，
// 供 Python 主线 via ctypes 毫秒级零开销调用（支持全周期表含过渡金属/镧系、固定原子与局部约束）。
#include <orcaview/forcefield/forcefield.hpp>

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <vector>

#ifdef _WIN32
#define OV_FF_EXPORT extern "C" __declspec(dllexport)
#else
#define OV_FF_EXPORT extern "C" __attribute__((visibility("default")))
#endif

OV_FF_EXPORT int ov_ff_version(void) {
    return 100;  // v1.0.0
}

OV_FF_EXPORT int ov_ff_optimize(
    int n_atoms,
    const int* atomic_numbers,
    const double* coords_in,
    int n_bonds,
    const int* bond_i,
    const int* bond_j,
    const double* bond_orders,
    int n_fixed,
    const int* fixed_atoms,
    int max_iterations,
    double grad_tol,
    double restraint_k,
    double* coords_out,
    double* out_energy,
    double* out_rms_grad,
    int* out_iterations,
    int* out_converged
) {
    if (n_atoms <= 0 || !atomic_numbers || !coords_in || !coords_out) {
        return -1;
    }
    try {
        using namespace ov::ff;
        Molecule mol;
        mol.atoms.reserve(static_cast<size_t>(n_atoms));
        for (int i = 0; i < n_atoms; ++i) {
            Atom a;
            int z = atomic_numbers[i];
            if (z < 1 || z > 118) z = 6;
            a.Z = z;
            const UffElement* el = element(z);
            a.symbol = el ? el->symbol : "C";
            a.pos = {coords_in[3 * i], coords_in[3 * i + 1], coords_in[3 * i + 2]};
            mol.atoms.push_back(std::move(a));
        }

        if (n_bonds > 0 && bond_i && bond_j) {
            mol.bonds.reserve(static_cast<size_t>(n_bonds));
            for (int k = 0; k < n_bonds; ++k) {
                int bi = bond_i[k];
                int bj = bond_j[k];
                if (bi < 0 || bi >= n_atoms || bj < 0 || bj >= n_atoms || bi == bj) {
                    continue;
                }
                double ord = (bond_orders && bond_orders[k] > 0.0) ? bond_orders[k] : 1.0;
                mol.bonds.push_back(Bond{bi, bj, ord});
            }
        } else if (n_atoms >= 2) {
            infer_bonds(mol);
        }

        OptimizeOptions opt;
        opt.max_iterations = std::max(1, max_iterations > 0 ? max_iterations : 800);
        opt.grad_tol = (grad_tol > 0.0) ? grad_tol : 1e-4;
        opt.restraint_k = (restraint_k >= 0.0) ? restraint_k : 0.0;
        if (n_fixed > 0 && fixed_atoms) {
            opt.fixed_atoms.reserve(static_cast<size_t>(n_fixed));
            for (int k = 0; k < n_fixed; ++k) {
                int idx = fixed_atoms[k];
                if (idx >= 0 && idx < n_atoms) {
                    opt.fixed_atoms.push_back(idx);
                }
            }
        }

        OptimizeResult res = optimize(mol, opt);
        for (int i = 0; i < n_atoms; ++i) {
            coords_out[3 * i] = res.molecule.atoms[i].pos.x;
            coords_out[3 * i + 1] = res.molecule.atoms[i].pos.y;
            coords_out[3 * i + 2] = res.molecule.atoms[i].pos.z;
        }
        if (out_energy) *out_energy = res.energy;
        if (out_rms_grad) *out_rms_grad = res.rms_gradient;
        if (out_iterations) *out_iterations = res.iterations;
        if (out_converged) *out_converged = res.converged ? 1 : 0;
        return 0;
    } catch (...) {
        return -2;
    }
}
