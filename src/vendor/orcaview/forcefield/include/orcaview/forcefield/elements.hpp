// ORCA View v2 — 力场优化器
// elements.hpp —— 元素表 + UFF 参数（键半径/平衡角/电负性/vdW/有效电荷）
//
// UFF（Universal Force Field，Rappé et al., JACS 1992, 114, 10024）的参数
// 单位：长度 Å、能量 kcal/mol、角度度。本表覆盖有机/生物/常见杂原子，
// 未覆盖的元素回退到「中性近似」（按周期表规律给保守默认值），并显式标记 approx。
#pragma once

#include <array>
#include <string>
#include <unordered_map>

namespace ov::ff {

// 原子「几何/杂化」类型。UFF 的 r1（键半径）与 theta0（平衡角）依赖中心原子几何。
enum class Geometry {
    Unknown = 0,
    SP3 = 1,        // 四面体 / 锥形（含 O 弯曲、N 锥形、S/P 弯曲）
    SP2 = 2,        // 三配位平面
    SP1 = 3,        // 直线
    Aromatic = 4,   // 芳香环内 sp2（键半径略短）
};

struct UffElement {
    int Z = 0;
    const char* symbol = "";
    double mass = 0.0;
    double rcov = 0.0;      // 共价半径（Å），仅用于键推断，非 UFF 参数
    double r1 = 0.0;        // UFF 键半径（Å）
    double theta0 = 0.0;    // UFF 默认平衡角（度）
    double x = 0.0;         // UFF/GMP 电负性（无量纲）
    double D = 0.0;         // vdW 势阱深（kcal/mol）
    double xi = 0.0;        // vdW 距离（Å）
    double Zeff = 0.0;      // 有效核电荷（键力常数用）
    bool approx = false;    // 参数为保守近似（非原论文精确值）
};

namespace detail {

// 基础表（sp3 / 默认几何参数）。非 approx 的键半径/平衡角/电负性/D/xi/Zeff 取自 UFF 原文表。
// 说明：UFF 原文按「元素×杂化」细分（如 C_3/C_R/C_2/C_1），细分覆盖在下方 geometry_override 里。
inline const std::array<UffElement, 62>& element_table() {
    static const std::array<UffElement, 62> t = {{
        {1,  "H",   1.008, 0.31, 0.354, 180.0,  2.886, 0.044, 2.886, 0.712, false},
        {5,  "B",  10.81,  0.84, 0.838, 109.47, 2.544, 0.180, 4.083, 1.755, false},
        {6,  "C",  12.011, 0.76, 0.757, 109.47, 2.544, 0.105, 3.851, 1.912, false},
        {7,  "N",  14.007, 0.71, 0.700, 106.70, 3.660, 0.069, 3.660, 2.544, false},
        {8,  "O",  15.999, 0.66, 0.658, 103.20, 3.500, 0.060, 3.500, 2.300, false},
        {9,  "F",  18.998, 0.57, 0.668, 180.0,  3.364, 0.050, 3.364, 1.735, false},
        {11, "Na", 22.990, 1.66, 1.539, 180.0,  2.594, 0.030, 3.088, 1.081, true},
        {14, "Si", 28.085, 1.11, 1.117, 109.47, 2.594, 0.402, 4.295, 2.323, false},
        {15, "P",  30.974, 1.07, 1.117,  93.50, 2.594, 0.305, 4.147, 2.863, false},
        {16, "S",  32.060, 1.05, 1.064,  92.10, 2.957, 0.274, 4.035, 2.703, false},
        {17, "Cl", 35.450, 1.02, 1.044, 180.0,  3.500, 0.227, 3.947, 2.348, true},
        {19, "K",  39.098, 2.03, 1.953, 180.0,  2.594, 0.035, 3.810, 1.165, true},
        {20, "Ca", 40.078, 1.76, 1.759, 180.0,  2.594, 0.238, 3.093, 1.000, true},
        {21, "Sc", 44.956, 1.44, 1.536, 180.0,  2.594, 0.005, 3.050, 1.000, true},
        {22, "Ti", 47.867, 1.32, 1.412, 180.0,  2.594, 0.017, 3.050, 1.000, true},
        {23, "V",  50.942, 1.22, 1.402, 180.0,  2.594, 0.016, 3.050, 1.000, true},
        {24, "Cr", 51.996, 1.18, 1.345, 180.0,  2.594, 0.015, 2.950, 1.000, true},
        {25, "Mn", 54.938, 1.17, 1.382, 180.0,  2.594, 0.013, 2.950, 1.000, true},
        {26, "Fe", 55.845, 1.32, 1.344, 180.0,  2.594, 0.013, 2.912, 2.000, true},
        {27, "Co", 58.933, 1.16, 1.322, 180.0,  2.594, 0.014, 2.950, 1.000, true},
        {28, "Ni", 58.693, 1.15, 1.240, 180.0,  2.594, 0.015, 2.900, 1.000, true},
        {29, "Cu", 63.546, 1.32, 1.302, 180.0,  2.594, 0.005, 3.495, 1.000, true},
        {30, "Zn", 65.380, 1.22, 1.193, 180.0,  2.594, 0.124, 3.040, 1.000, true},
        {35, "Br", 79.904, 1.20, 1.192, 180.0,  3.500, 0.251, 4.189, 2.519, true},
        {39, "Y",  88.906, 1.50, 1.508, 180.0,  2.594, 0.050, 3.100, 1.000, true},
        {40, "Zr", 91.224, 1.50, 1.508, 180.0,  2.594, 0.069, 3.100, 1.000, true},
        {41, "Nb", 92.906, 1.40, 1.431, 180.0,  2.594, 0.059, 3.100, 1.000, true},
        {42, "Mo", 95.950, 1.30, 1.296, 180.0,  2.594, 0.056, 3.100, 1.000, true},
        {43, "Tc", 98.000, 1.35, 1.298, 180.0,  2.594, 0.048, 3.000, 1.000, true},
        {44, "Ru", 101.07, 1.25, 1.245, 180.0,  2.594, 0.056, 3.000, 1.000, true},
        {45, "Rh", 102.91, 1.25, 1.245, 180.0,  2.594, 0.037, 3.000, 1.000, true},
        {46, "Pd", 106.42, 1.28, 1.283, 180.0,  2.594, 0.048, 3.000, 1.000, true},
        {47, "Ag", 107.87, 1.44, 1.536, 180.0,  2.594, 0.036, 3.050, 1.000, true},
        {48, "Cd", 112.41, 1.40, 1.403, 180.0,  2.594, 0.228, 2.900, 1.000, true},
        {53, "I",  126.904, 1.39, 1.382, 180.0,  3.500, 0.339, 4.500, 2.650, true},
        {57, "La", 138.905, 1.80, 2.090, 180.0, 1.34, 0.017, 3.300, 1.000, true},
        {58, "Ce", 140.116, 1.80, 2.026, 180.0, 1.34, 0.013, 3.300, 1.000, true},
        {59, "Pr", 140.908, 1.80, 1.994, 180.0, 1.34, 0.010, 3.300, 1.000, true},
        {60, "Nd", 144.242, 1.80, 1.956, 180.0, 1.34, 0.010, 3.300, 1.000, true},
        {61, "Pm", 145.000, 1.80, 1.927, 180.0, 1.34, 0.009, 3.300, 1.000, true},
        {62, "Sm", 150.360, 1.80, 1.900, 180.0, 1.34, 0.008, 3.300, 1.000, true},
        {63, "Eu", 151.964, 1.80, 1.867, 180.0, 1.34, 0.008, 3.300, 1.000, true},
        {64, "Gd", 157.250, 1.80, 1.840, 180.0, 1.34, 0.009, 3.300, 1.000, true},
        {65, "Tb", 158.925, 1.80, 1.812, 180.0, 1.34, 0.007, 3.300, 1.000, true},
        {66, "Dy", 162.500, 1.80, 1.785, 180.0, 1.34, 0.007, 3.300, 1.000, true},
        {67, "Ho", 164.930, 1.80, 1.759, 180.0, 1.34, 0.007, 3.300, 1.000, true},
        {68, "Er", 167.259, 1.80, 1.736, 180.0, 1.34, 0.007, 3.300, 1.000, true},
        {69, "Tm", 168.934, 1.80, 1.710, 180.0, 1.34, 0.006, 3.300, 1.000, true},
        {70, "Yb", 173.045, 1.80, 1.688, 180.0, 1.34, 0.228, 3.300, 1.000, true},
        {71, "Lu", 174.967, 1.80, 1.664, 180.0, 1.34, 0.041, 3.300, 1.000, true},
        {72, "Hf", 178.490, 1.50, 1.570, 180.0, 2.594, 0.072, 3.100, 1.000, true},
        {73, "Ta", 180.948, 1.40, 1.397, 180.0, 2.594, 0.081, 3.100, 1.000, true},
        {74, "W",  183.840, 1.30, 1.304, 180.0, 2.594, 0.067, 3.100, 1.000, true},
        {75, "Re", 186.207, 1.30, 1.314, 180.0, 2.594, 0.066, 3.000, 1.000, true},
        {76, "Os", 190.230, 1.28, 1.242, 180.0, 2.594, 0.037, 3.000, 1.000, true},
        {77, "Ir", 192.217, 1.28, 1.245, 180.0, 2.594, 0.073, 3.000, 1.000, true},
        {78, "Pt", 195.084, 1.36, 1.208, 180.0, 2.594, 0.080, 3.005, 1.000, true},
        {79, "Au", 196.967, 1.36, 1.330, 180.0, 2.594, 0.039, 3.293, 1.000, true},
        {80, "Hg", 200.590, 1.32, 1.375, 180.0, 2.594, 0.385, 3.000, 1.000, true},
        {81, "Tl", 204.380, 1.70, 1.958, 180.0, 1.85, 0.291, 3.500, 1.000, true},
        {82, "Pb", 207.200, 1.70, 1.728, 180.0, 1.85, 0.583, 3.500, 1.000, true},
        {83, "Bi", 208.980, 1.60, 1.549, 180.0, 1.85, 0.518, 3.500, 1.000, true},
    }};
    return t;
}

} // namespace detail

// 按原子序数查元素；未知返回 nullptr。
inline const UffElement* element(int Z) {
    for (const auto& e : detail::element_table())
        if (e.Z == Z) return &e;
    return nullptr;
}

// 按符号查元素（大小写不敏感的首字母大写匹配）。
inline const UffElement* element(const std::string& symbol) {
    std::string s = symbol;
    if (!s.empty()) {
        s[0] = static_cast<char>(std::toupper(static_cast<unsigned char>(s[0])));
        for (size_t i = 1; i < s.size(); ++i)
            s[i] = static_cast<char>(std::tolower(static_cast<unsigned char>(s[i])));
    }
    for (const auto& e : detail::element_table())
        if (std::string(e.symbol) == s) return &e;
    return nullptr;
}

// 由符号回填原子序数（read_xyz 用）。
inline int atomic_number(const std::string& symbol) {
    const UffElement* e = element(symbol);
    return e ? e->Z : 0;
}

// 共价半径（键推断用）。
inline double covalent_radius(int Z) {
    const UffElement* e = element(Z);
    return e ? e->rcov : 0.77; // 未知回退碳半径
}

// 更直接的接口：返回几何细分后的键半径与平衡角（未覆盖则回退元素基础值）。
inline double uff_r1(const UffElement& e, Geometry g) {
    switch (e.Z) {
        case 6:  return g == Geometry::SP3 ? 0.757 : g == Geometry::SP2 ? 0.732 : g == Geometry::SP1 ? 0.706 : g == Geometry::Aromatic ? 0.729 : e.r1;
        case 7:  return g == Geometry::SP3 ? 0.700 : g == Geometry::SP2 ? 0.685 : g == Geometry::SP1 ? 0.656 : g == Geometry::Aromatic ? 0.699 : e.r1;
        case 8:  return g == Geometry::SP3 ? 0.658 : g == Geometry::SP2 ? 0.634 : g == Geometry::SP1 ? 0.639 : g == Geometry::Aromatic ? 0.680 : e.r1;
        case 5:  return g == Geometry::SP3 ? 0.838 : 0.790;
        case 14: return g == Geometry::SP3 ? 1.117 : g == Geometry::SP2 ? 1.082 : g == Geometry::SP1 ? 1.042 : 1.082;
        case 15: return g == Geometry::SP3 ? 1.117 : g == Geometry::SP2 ? 1.039 : g == Geometry::SP1 ? 1.001 : 1.039;
        case 16: return g == Geometry::SP3 ? 1.064 : g == Geometry::SP2 ? 0.854 : g == Geometry::SP1 ? 0.822 : 0.854;
        default: return e.r1;
    }
}

inline double uff_theta0(const UffElement& e, Geometry g) {
    switch (e.Z) {
        case 6:  return g == Geometry::SP3 ? 109.47 : (g == Geometry::SP2 || g == Geometry::Aromatic) ? 120.0 : g == Geometry::SP1 ? 180.0 : e.theta0;
        case 7:  return g == Geometry::SP3 ? 106.70 : (g == Geometry::SP2 || g == Geometry::Aromatic) ? 120.0 : g == Geometry::SP1 ? 180.0 : e.theta0;
        case 8:  return g == Geometry::SP3 ? 104.51 : (g == Geometry::SP2 || g == Geometry::Aromatic) ? 120.0 : g == Geometry::SP1 ? 180.0 : e.theta0;
        case 5:  return g == Geometry::SP3 ? 109.47 : 120.0;
        case 14: return g == Geometry::SP3 ? 109.47 : (g == Geometry::SP2 || g == Geometry::Aromatic) ? 120.0 : 180.0;
        case 15: return g == Geometry::SP3 ? 93.50 : (g == Geometry::SP2 || g == Geometry::Aromatic) ? 120.0 : 180.0;
        case 16: return g == Geometry::SP3 ? 92.10 : (g == Geometry::SP2 || g == Geometry::Aromatic) ? 120.0 : 180.0;
        default: return e.theta0;
    }
}

} // namespace ov::ff
