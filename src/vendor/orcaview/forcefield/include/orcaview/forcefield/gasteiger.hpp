// ORCA View v2 — 力场优化器
// gasteiger.hpp —— Gasteiger–Marsili 部分电荷（迭代电负性均衡，PEOE）
//
// 算法与参数精确移植自 RDKit GasteigerCharges.cpp / GasteigerParams.cpp
// （Ref: Gasteiger & Marsili, Tetrahedron 1980, 36, 3219）。
// 单位：电荷（e）。
#pragma once

#include "elements.hpp"
#include "molecule.hpp"

#include <vector>

namespace ov::ff {

struct GasteigerParam {
    double a = 0.0, b = 0.0, c = 0.0;
    bool valid = false;
};

// 依元素 + 杂化返回 (a,b,c)；未知元素返回 valid=false（电荷恒 0，不参与均衡）。
inline GasteigerParam gasteiger_param(int Z, Geometry g) {
    const double* v3 = nullptr;
    const double* v2 = nullptr;
    const double* v1 = nullptr;
    switch (Z) {
        case 1:  { static const double t[3] = {7.17, 6.24, -0.56};      return {t[0], t[1], t[2], true}; }
        case 6:  { static const double a[3] = {7.98, 9.18, 1.88};
                   static const double b[3] = {8.79, 9.32, 1.51};
                   static const double c[3] = {10.39, 9.45, 0.73};      v3 = a; v2 = b; v1 = c; break; }
        case 7:  { static const double a[3] = {11.54, 10.82, 1.36};
                   static const double b[3] = {12.87, 11.15, 0.85};
                   static const double c[3] = {15.68, 11.7, -0.27};     v3 = a; v2 = b; v1 = c; break; }
        case 8:  { static const double a[3] = {14.18, 12.92, 1.39};
                   static const double b[3] = {17.07, 13.79, 0.47};     v3 = a; v2 = b; break; }
        case 9:  { static const double a[3] = {14.66, 13.85, 2.31};     return {a[0], a[1], a[2], true}; }
        case 17: { static const double a[3] = {11.00, 9.69, 1.35};      return {a[0], a[1], a[2], true}; }
        case 35: { static const double a[3] = {10.08, 8.47, 1.16};      return {a[0], a[1], a[2], true}; }
        case 53: { static const double a[3] = {9.9, 7.96, 0.96};        return {a[0], a[1], a[2], true}; }
        case 16: { static const double a[3] = {10.14, 9.13, 1.38};
                   static const double b[3] = {10.88, 9.49, 1.33};      v3 = a; v2 = b; break; }
        case 15: { static const double a[3] = {8.90, 8.24, 0.96};
                   static const double b[3] = {9.665, 8.530, 0.735};    v3 = a; v2 = b; break; }
        case 14: { static const double a[3] = {7.300, 6.567, 0.657};
                   static const double b[3] = {7.905, 6.748, 0.443};
                   static const double c[3] = {9.065, 7.027, -0.002};   v3 = a; v2 = b; v1 = c; break; }
        case 5:  { static const double a[3] = {5.980, 6.820, 1.605};
                   static const double b[3] = {6.420, 6.807, 1.322};    v3 = a; v2 = b; break; }
        case 12: { static const double a[3] = {3.300, 5.587, 2.447};
                   static const double b[3] = {3.565, 5.572, 2.197};
                   static const double c[3] = {4.040, 5.472, 1.823};    v3 = a; v2 = b; v1 = c; break; }
        case 13: { static const double a[3] = {5.375, 4.953, 0.867};
                   static const double b[3] = {5.795, 5.020, 0.695};    v3 = a; v2 = b; break; }
        default: return {};
    }
    const double* v = (g == Geometry::SP2 && v2) ? v2 : (g == Geometry::SP1 && v1) ? v1 : v3;
    if (!v) return {};
    return {v[0], v[1], v[2], true};
}

// 计算所有原子的 Gasteiger 电荷（12 次迭代，阻尼逐步减半）。
// 原子的杂化类型用 geom 传入（与本力场的 type_atoms 一致）。
inline std::vector<double> gasteiger_charges(const Molecule& m, const std::vector<Geometry>& geom) {
    const int n = static_cast<int>(m.atoms.size());
    std::vector<GasteigerParam> p(n);
    std::vector<double> q(n, 0.0), ionX(n, 0.0);
    for (int i = 0; i < n; ++i) {
        p[i] = gasteiger_param(m.atoms[i].Z, geom[i]);
        if (p[i].valid) ionX[i] = (m.atoms[i].Z == 1) ? 20.02 : (p[i].a + p[i].b + p[i].c);
    }
    constexpr double IONXH = 20.02;
    double damp = 0.5;
    for (int it = 0; it < 12; ++it) {
        std::vector<double> energ(n, 0.0);
        for (int i = 0; i < n; ++i)
            if (p[i].valid) energ[i] = p[i].a + q[i] * (p[i].b + p[i].c * q[i]);
        std::vector<double> dq(n, 0.0);
        for (const auto& bd : m.bonds) {
            const int i = bd.i, j = bd.j;
            if (!p[i].valid || !p[j].valid) continue;
            const double dx = energ[j] - energ[i];
            dq[i] += dx / ((dx < 0.0) ? ionX[j] : ionX[i]);
            const double dx2 = energ[i] - energ[j];
            dq[j] += dx2 / ((dx2 < 0.0) ? ionX[i] : ionX[j]);
        }
        for (int i = 0; i < n; ++i) q[i] += damp * dq[i];
        damp *= 0.5;
    }
    return q;
}

} // namespace ov::ff
