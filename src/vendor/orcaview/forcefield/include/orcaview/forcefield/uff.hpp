// ORCA View v2 — 力场优化器
// uff.hpp —— 简化 UFF 力场：键伸缩 / 角弯 / 扭转 / 反转(平面性) / 范德华
//
// 采用 UFF（Rappé 1992）的键长公式与元素参数，能量/解析梯度全部解析给出，
// 并在测试里用中心差分校验梯度。单位：Å、kcal/mol、弧度。
#pragma once

#include "elements.hpp"
#include "gasteiger.hpp"
#include "molecule.hpp"

#include <algorithm>
#include <cmath>
#include <functional>
#include <vector>

namespace ov::ff {

constexpr double kPi = 3.14159265358979323846;
constexpr double kDeg2Rad = kPi / 180.0;
constexpr double kCoulomb = 332.0637;   // kcal·Å/mol·e²

// ---------- 键推断（供裸 .xyz / 无键结构使用） ----------

// 判断原子是否为「sp2 可成芳香环」的元素（用于芳香环检测的粗略规则）。
inline bool sp2_capable(int Z) {
    return Z == 6 || Z == 7 || Z == 8 || Z == 16 || Z == 15 || Z == 5;
}

// 找出所有长度 ≤ max_len 的简单环（返回环上的原子下标）。
inline std::vector<std::vector<int>> find_rings(const Molecule& m, int max_len = 6) {
    const auto adj = m.adjacency();
    const int n = static_cast<int>(m.atoms.size());
    std::vector<std::vector<int>> rings;
    // DFS：从 start 出发找回到 start 的简单环，只记录「start 是环内最小下标」避免重复。
    std::vector<int> path;
    std::vector<bool> in_path(n, false);

    std::function<void(int, int)> dfs = [&](int start, int u) {
        for (int v : adj[u]) {
            if (v < start) continue;               // 保证 start 最小
            if (v == start && (int)path.size() >= 3 && (int)path.size() <= max_len) {
                rings.push_back(path);             // 找到一个环（path 里已有完整顶点，不含 start）
                continue;
            }
            if (in_path[v]) continue;
            if ((int)path.size() >= max_len) continue;
            in_path[v] = true;
            path.push_back(v);
            dfs(start, v);
            path.pop_back();
            in_path[v] = false;
        }
    };

    for (int s = 0; s < n; ++s) {
        in_path[s] = true;
        dfs(s, s);
        in_path[s] = false;
    }
    return rings;
}

// 芳香环检测：5/6 元环、全为 sp2 可成环元素、环内每个原子配位数 ≤3（sp3 四配位不可能芳香）。
// 返回每个原子是否芳香，并把芳香环内的键级升到 1.5。
inline std::vector<bool> detect_aromatic(Molecule& m) {
    const int n = static_cast<int>(m.atoms.size());
    const auto adj = m.adjacency();
    std::vector<bool> arom(n, false);
    const auto rings = find_rings(m, 6);
    for (const auto& ring : rings) {
        if (ring.size() != 5 && ring.size() != 6) continue;
        bool ok = true;
        for (int a : ring) {
            if (!sp2_capable(m.atoms[a].Z)) { ok = false; break; }
            if (adj[a].size() > 3) { ok = false; break; }   // 四配位（sp3）→ 非芳香
        }
        if (!ok) continue;
        for (int a : ring) arom[a] = true;
        // 环内键升为 1.5
        for (size_t k = 0; k < ring.size(); ++k) {
            int u = ring[k], v = ring[(k + 1) % ring.size()];
            for (auto& b : m.bonds) {
                if ((b.i == u && b.j == v) || (b.i == v && b.j == u)) b.order = 1.5;
            }
        }
    }
    return arom;
}

// 由几何推断键（距离 + 短键升级 + 芳香环）。会填充 m.bonds（order）。
inline void infer_bonds(Molecule& m) {
    m.bonds.clear();
    const int n = static_cast<int>(m.atoms.size());
    for (int i = 0; i < n; ++i) {
        for (int j = i + 1; j < n; ++j) {
            const UffElement* ei = element(m.atoms[i].Z);
            const UffElement* ej = element(m.atoms[j].Z);
            const double rcov_sum = (ei ? ei->rcov : 0.77) + (ej ? ej->rcov : 0.77);
            const double r = norm(m.atoms[i].pos - m.atoms[j].pos);
            if (r < 1.25 * rcov_sum) {
                Bond b;
                b.i = i; b.j = j; b.order = 1.0;
                // 短键升级：与 UFF 单键半径和比较
                const double r1 = (ei ? uff_r1(*ei, Geometry::SP3) : 0.77)
                                + (ej ? uff_r1(*ej, Geometry::SP3) : 0.77);
                const double ratio = r / (r1 > 0 ? r1 : 1.0);
                if (ratio < 0.80) b.order = 3.0;
                else if (ratio < 0.90) b.order = 2.0;
                m.bonds.push_back(b);
            }
        }
    }
    detect_aromatic(m);
}

// ---------- 原子杂化/几何类型 ----------
// 依「配位数 + 键级 + 是否芳香」推断：sp3 / sp2 / sp1 / 芳香。
inline std::vector<Geometry> type_atoms(const Molecule& m) {
    const int n = static_cast<int>(m.atoms.size());
    const auto adj = m.adjacency();
    std::vector<Geometry> g(n, Geometry::Unknown);

    // 邻接表带键级（方便取某原子的成键情况）
    std::vector<std::vector<std::pair<int, double>>> adj_bo(n);
    for (const auto& b : m.bonds) {
        adj_bo[b.i].push_back({b.j, b.order});
        adj_bo[b.j].push_back({b.i, b.order});
    }

    auto max_order = [&](int a) {
        double mo = 0;
        for (auto& p : adj_bo[a]) mo = std::max(mo, p.second);
        return mo;
    };
    auto valence = [&](int a) {
        double v = 0;
        for (auto& p : adj_bo[a]) v += p.second;
        return v;
    };

    for (int i = 0; i < n; ++i) {
        const int Z = m.atoms[i].Z;
        const int coord = static_cast<int>(adj_bo[i].size());
        const double mo = max_order(i);
        const double val = valence(i);
        if (Z == 1 || Z == 9 || Z == 17 || Z == 35 || Z == 53) {
            // H 与卤素：端基，无角度意义
            g[i] = Geometry::SP3;
            continue;
        }
        // 芳香：有任一邻键键级为 1.5
        bool aromatic = false;
        for (auto& p : adj_bo[i]) if (std::fabs(p.second - 1.5) < 1e-9) { aromatic = true; break; }

        if (aromatic) { g[i] = Geometry::Aromatic; continue; }
        if (mo >= 2.5) { g[i] = Geometry::SP1; continue; }         // 三键 → sp
        // 两根双键且二配位（CO2、丙二烯/累积双键中心碳）→ 直线 sp
        int n_mult = 0;
        for (auto& p : adj_bo[i]) if (p.second >= 1.5) ++n_mult;
        if (n_mult >= 2 && coord == 2) { g[i] = Geometry::SP1; continue; }
        if (mo >= 1.5) { g[i] = Geometry::SP2; continue; }         // 双键 → sp2
        // 全是单键：按配位数（胺/醚/膦/硫醚默认锥形/弯曲）
        if (Z == 6) {
            g[i] = (coord >= 4) ? Geometry::SP3 : (coord == 3 ? Geometry::SP2 : Geometry::SP3);
        } else {
            g[i] = Geometry::SP3;
        }
        (void)val;
    }
    return g;
}

// ---------- UFF 能量 + 解析梯度 ----------

// 过渡金属配位几何 → 理想键角（度）。init_angle 用于区分 cis/trans。
inline double metal_theta0_deg(int Z, int CN, double init_angle_deg) {
    if (CN <= 1) return 180.0;
    switch (CN) {
        case 2: return 180.0;                      // 直线
        case 3: return 120.0;                      // 三角平面
        case 4: {
            // 平面四方（d8：Pt/Pd/Ni/Au，Cu²⁺ 常四方）vs 四面体
            const bool sq = (Z == 78 || Z == 46 || Z == 28 || Z == 79 || Z == 29);
            if (sq) return (init_angle_deg >= 135.0) ? 180.0 : 90.0;
            return 109.47;                         // 四面体
        }
        case 5:                                    // 三角双锥（轴向-赤道 90 / 赤道-赤道 120 / 轴-轴 180，近似 90/180）
            return (init_angle_deg >= 135.0) ? 180.0 : 90.0;
        case 6:                                    // 八面体
            return (init_angle_deg >= 135.0) ? 180.0 : 90.0;
        case 7:                                    // 五角双锥：赤道 72 / 轴-赤道 90 / 轴-轴 180（近似 72/180）
            return (init_angle_deg >= 135.0) ? 180.0 : 72.0;
        case 8:                                    // 方反棱柱：~70~110（近似 72/180）
            return (init_angle_deg >= 135.0) ? 180.0 : 72.0;
        default:                                   // CN>=9：三帽三棱柱/二十面体，更紧密
            return (init_angle_deg >= 135.0) ? 180.0 : 63.0;
    }
}

class UffForceField {
public:
    struct Parameters {
        bool electrostatics = true;    // Gasteiger 电荷 + Coulomb（氢键/极性必需）
        double vdw_14_scale = 0.5;     // 1-4 vdW 缩放
        double elec_14_scale = 0.75;   // 1-4 静电缩放
        double k_linear_bend = 20.0;   // 直线弯曲刚度 kcal/mol/rad²
        double k_metal_angle = 70.0;   // 金属配位角刚度 kcal/mol/rad²
        double w_bond = 1.0, w_angle = 1.0, w_torsion = 1.0, w_inversion = 1.0, w_vdw = 1.0, w_elec = 1.0;
    };

    explicit UffForceField(const Molecule& mol, const Parameters& p = {}) : mol_(mol), p_(p) {
        build();
    }

    int num_atoms() const { return n_; }
    const Molecule& molecule() const { return mol_; }
    const std::vector<Geometry>& geometry() const { return geom_; }
    const std::vector<double>& charges() const { return charges_; }

    // 二面角（度，与本力场能量/梯度同一约定），供外部分析/测试使用。
    double dihedral_deg(int i, int j, int k, int l) const {
        return dihedral(i, j, k, l) * 180.0 / kPi;
    }

    void set_positions(const double* x) {
        for (int i = 0; i < n_; ++i) pos_[i] = {x[3 * i], x[3 * i + 1], x[3 * i + 2]};
    }
    void get_positions(double* x) const {
        for (int i = 0; i < n_; ++i) { x[3 * i] = pos_[i].x; x[3 * i + 1] = pos_[i].y; x[3 * i + 2] = pos_[i].z; }
    }

    double energy() const {
        double e = 0.0;
        for (const auto& b : bonds_) {
            const Vec3 d = pos_[b.i] - pos_[b.j];
            const double r = norm(d);
            const double dr = r - b.r0;
            e += p_.w_bond * 0.5 * b.k * dr * dr;
        }
        for (const auto& a : angles_) e += p_.w_angle * angle_energy(a);
        for (const auto& t : torsions_) e += p_.w_torsion * torsion_energy(t);
        for (const auto& iv : inversions_) e += p_.w_inversion * inversion_energy(iv);
        for (const auto& v : vdws_) e += p_.w_vdw * vdw_energy(v);
        for (const auto& el : elecs_) e += p_.w_elec * elec_energy(el);
        return e;
    }

    void gradient(double* g) const {
        std::fill(g, g + 3 * n_, 0.0);
        // 键
        for (const auto& b : bonds_) {
            const Vec3 d = pos_[b.i] - pos_[b.j];
            const double r = norm(d);
            if (r < 1e-12) continue;
            const double f = p_.w_bond * b.k * (r - b.r0) / r;   // 标量（乘方向后即梯度）
            const Vec3 gr = d * f;
            g[3 * b.i + 0] += gr.x; g[3 * b.i + 1] += gr.y; g[3 * b.i + 2] += gr.z;
            g[3 * b.j + 0] -= gr.x; g[3 * b.j + 1] -= gr.y; g[3 * b.j + 2] -= gr.z;
        }
        // 角
        for (const auto& a : angles_) angle_gradient(a, g);
        // 扭转
        for (const auto& t : torsions_) torsion_gradient(t, g);
        // 反转
        for (const auto& iv : inversions_) inversion_gradient(iv, g);
        // vdW
        for (const auto& v : vdws_) {
            const Vec3 d = pos_[v.i] - pos_[v.j];
            const double r = norm(d);
            if (r < 1e-12) continue;
            const double r6 = std::pow(v.x / r, 6);
            const double dedr = p_.w_vdw * v.scale * 12.0 * v.D * r6 / r * (1.0 - r6);
            const Vec3 gr = d * (dedr / r);
            g[3 * v.i + 0] += gr.x; g[3 * v.i + 1] += gr.y; g[3 * v.i + 2] += gr.z;
            g[3 * v.j + 0] -= gr.x; g[3 * v.j + 1] -= gr.y; g[3 * v.j + 2] -= gr.z;
        }
        // 静电（Coulomb）
        for (const auto& el : elecs_) {
            const Vec3 d = pos_[el.i] - pos_[el.j];
            const double r = norm(d);
            if (r < 1e-12) continue;
            const double dedr = -p_.w_elec * el.scale * kCoulomb * el.qiqj / (r * r);
            const Vec3 gr = d * (dedr / r);
            g[3 * el.i + 0] += gr.x; g[3 * el.i + 1] += gr.y; g[3 * el.i + 2] += gr.z;
            g[3 * el.j + 0] -= gr.x; g[3 * el.j + 1] -= gr.y; g[3 * el.j + 2] -= gr.z;
        }
    }

    double energy_and_gradient(double* g) const {
        const double e = energy();
        gradient(g);
        return e;
    }

    // 各分项能量分解（调试/分析用）
    struct Breakdown {
        double bond = 0, angle = 0, torsion = 0, inversion = 0, vdw = 0, elec = 0, total = 0;
        int n_bond = 0, n_angle = 0, n_torsion = 0, n_inversion = 0, n_vdw = 0, n_elec = 0;
    };
    Breakdown breakdown() const {
        Breakdown r;
        for (const auto& b : bonds_) {
            const double d = norm(pos_[b.i] - pos_[b.j]) - b.r0;
            r.bond += p_.w_bond * 0.5 * b.k * d * d; ++r.n_bond;
        }
        for (const auto& a : angles_) { r.angle += p_.w_angle * angle_energy(a); ++r.n_angle; }
        for (const auto& t : torsions_) { r.torsion += p_.w_torsion * torsion_energy(t); ++r.n_torsion; }
        for (const auto& iv : inversions_) { r.inversion += p_.w_inversion * inversion_energy(iv); ++r.n_inversion; }
        for (const auto& v : vdws_) { r.vdw += p_.w_vdw * vdw_energy(v); ++r.n_vdw; }
        for (const auto& e : elecs_) { r.elec += p_.w_elec * elec_energy(e); ++r.n_elec; }
        r.total = r.bond + r.angle + r.torsion + r.inversion + r.vdw + r.elec;
        return r;
    }

private:
    struct BondP { int i, j; double r0, k; };
    struct AngleP { int i, j, k; double K, C0, C1, C2; bool linear; double theta0; };
    struct TorsionP { int i, j, k, l; double V, n, kn; };
    struct InversionP { int center, a, b, c; double K; };
    struct VdwP { int i, j; double D, x, scale; };
    struct ElecP { int i, j; double qiqj, scale; };

    Molecule mol_;
    Parameters p_;
    int n_ = 0;
    std::vector<Geometry> geom_;
    std::vector<Vec3> pos_;
    std::vector<BondP> bonds_;
    std::vector<AngleP> angles_;
    std::vector<TorsionP> torsions_;
    std::vector<InversionP> inversions_;
    std::vector<VdwP> vdws_;
    std::vector<ElecP> elecs_;
    std::vector<double> charges_;
    std::vector<std::vector<int>> gdist_;

    double r1(int i) const { const UffElement* e = element(mol_.atoms[i].Z); return e ? uff_r1(*e, geom_[i]) : 0.77; }
    double Zeff(int i) const { const UffElement* e = element(mol_.atoms[i].Z); return e ? e->Zeff : 1.0; }
    double xi(int i) const { const UffElement* e = element(mol_.atoms[i].Z); return e ? e->xi : 3.5; }
    double Dwell(int i) const { const UffElement* e = element(mol_.atoms[i].Z); return e ? e->D : 0.05; }

    // 安全取元素（未知元素回退碳近似），避免空指针。
    static const UffElement& elem_or_carbon(int Z) {
        static const UffElement carbon{6, "C", 12.011, 0.76, 0.757, 109.47, 2.544, 0.105, 3.851, 1.912, false};
        const UffElement* e = element(Z);
        return e ? *e : carbon;
    }
    const UffElement& elem(int i) const { return elem_or_carbon(mol_.atoms[i].Z); }

    void build() {
        n_ = static_cast<int>(mol_.atoms.size());
        pos_.resize(n_);
        for (int i = 0; i < n_; ++i) pos_[i] = mol_.atoms[i].pos;

        // 元素符号回填 Z（read_xyz 场景）
        for (auto& a : mol_.atoms) if (a.Z == 0) a.Z = atomic_number(a.symbol);

        geom_ = type_atoms(mol_);
        gdist_ = graph_distance_matrix(mol_);
        const auto adj = mol_.adjacency();

        // 键
        for (const auto& b : mol_.bonds) {
            const int i = b.i, j = b.j;
            const double ri = r1(i), rj = r1(j);
            const UffElement* ei = element(mol_.atoms[i].Z);
            const UffElement* ej = element(mol_.atoms[j].Z);
            const double xi_ = ei ? ei->x : 2.5, xj_ = ej ? ej->x : 2.5;
            const double n_bo = std::max(1.0, b.order);
            const double rBO = -0.1332 * (ri + rj) * std::log(n_bo);
            const double sqx = std::sqrt(xi_) - std::sqrt(xj_);
            const double rEN = (ri * rj * sqx * sqx) / (xi_ * ri + xj_ * rj + 1e-12);
            const double r0 = ri + rj + rBO + rEN;
            const double k = 664.12 * Zeff(i) * Zeff(j) / (r0 * r0 * r0);
            bonds_.push_back({i, j, r0, k});
        }

        // 角：中心 j，两个邻居 i, k
        for (int j = 0; j < n_; ++j) {
            const auto& ns = adj[j];
            for (size_t a = 0; a < ns.size(); ++a) {
                for (size_t b = a + 1; b < ns.size(); ++b) {
                    const int i = ns[a], k = ns[b];
                    const bool is_metal = (mol_.atoms[j].Z >= 21);
                    // 金属中心：按配位数 + 初始角判几何（cis/trans），用简谐角项
                    double th0_deg;
                    if (is_metal) {
                        const Vec3 u = pos_[i] - pos_[j], w = pos_[k] - pos_[j];
                        const double lu = norm(u), lw = norm(w);
                        double c = (lu > 1e-12 && lw > 1e-12) ? dot(u, w) / (lu * lw) : 1.0;
                        const double init_deg = std::acos(std::clamp(c, -1.0, 1.0)) * 180.0 / kPi;
                        th0_deg = metal_theta0_deg(mol_.atoms[j].Z, static_cast<int>(ns.size()), init_deg);
                    } else {
                        th0_deg = uff_theta0(elem(j), geom_[j]);
                    }
                    const double th0 = th0_deg * kDeg2Rad;
                    AngleP ap;
                    ap.i = i; ap.j = j; ap.k = k; ap.theta0 = th0;
                    if (is_metal) {
                        ap.linear = true; ap.K = p_.k_metal_angle; ap.C0 = ap.C1 = ap.C2 = 0;   // 简谐
                    } else if (th0_deg > 175.0) {
                        ap.linear = true; ap.K = p_.k_linear_bend; ap.C0 = ap.C1 = ap.C2 = 0;
                    } else {
                        ap.linear = false;
                        // UFF 角力常数（用自然键长）
                        const double rIJ = natural_bond(i, j);
                        const double rJK = natural_bond(j, k);
                        const double cosT = std::cos(th0);
                        const double rIK = std::sqrt(rIJ * rIJ + rJK * rJK - 2 * rIJ * rJK * cosT);
                        const double sin2 = 1.0 - cosT * cosT;
                        const double K = 664.12 * Zeff(i) * Zeff(k) / std::pow(rIK, 5)
                                       * (3.0 * rIJ * rJK * sin2 - rIK * rIK * cosT);
                        if (K < 1.0) ap.K = 1.0;   // 兜底，防异常小/负
                        else ap.K = K;
                        const double C2 = 1.0 / (4.0 * sin2 + 1e-12);
                        const double C1 = -4.0 * C2 * cosT;
                        const double C0 = C2 * (2.0 * cosT * cosT + 1.0);
                        ap.C0 = C0; ap.C1 = C1; ap.C2 = C2;
                    }
                    angles_.push_back(ap);
                }
            }
        }

        // 扭转：中心键 (j,k)，侧链 i（j 的邻居）与 l（k 的邻居）
        for (const auto& b : mol_.bonds) {
            const int j = b.i, k = b.j;
            const double o = b.order;
            if (o >= 2.5) continue;   // 三键无需扭转
            double V, n, phi0;
            if (o >= 1.5) { V = (o >= 2.0) ? 45.0 : 15.0; n = 2.0; phi0 = 180.0; }
            else { V = 2.0; n = 3.0; phi0 = 0.0; }   // 单键：φ0=0 使交错式为极小（本实现 dihedral 约定下）
            const double kn = std::cos(n * phi0 * kDeg2Rad);
            for (int i : adj[j]) {
                if (i == k) continue;
                for (int l : adj[k]) {
                    if (l == j || l == i) continue;
                    torsions_.push_back({i, j, k, l, V, n, kn});
                }
            }
        }

        // 反转：sp2/芳香中心的三邻居平面性（E = K |ûa+ûb+ûc|²）
        for (int c = 0; c < n_; ++c) {
            if ((geom_[c] != Geometry::SP2 && geom_[c] != Geometry::Aromatic)) continue;
            if (adj[c].size() < 3) continue;
            const int Z = mol_.atoms[c].Z;
            const double K = (Z == 7 || Z == 8) ? 50.0 : 22.0;
            inversions_.push_back({c, adj[c][0], adj[c][1], adj[c][2], K});
        }

        // vdW：1-2 / 1-3 跳过（键/角已覆盖）；1-4 缩放（给 gauche 惩罚、约束柔性链，
        // 避免大分子二面角乱转导致构型变化过大）；1-5 及更远全强度。
        for (int i = 0; i < n_; ++i) {
            for (int j = i + 1; j < n_; ++j) {
                const int d = gdist_[i][j];
                if (d < 3) continue;       // 1-2 / 1-3 跳过
                const double scale = (d == 3) ? p_.vdw_14_scale : 1.0;
                const double xij = std::sqrt(xi(i) * xi(j));
                const double Dij = std::sqrt(std::max(0.0, Dwell(i) * Dwell(j)));
                vdws_.push_back({i, j, Dij, xij, scale});
            }
        }

        // 静电（Coulomb）：Gasteiger 部分电荷；1-4 缩放、1-5 及更远全强度。
        if (p_.electrostatics) {
            charges_ = gasteiger_charges(mol_, geom_);
            for (int i = 0; i < n_; ++i) {
                for (int j = i + 1; j < n_; ++j) {
                    const int d = gdist_[i][j];
                    if (d < 3) continue;   // 1-2 / 1-3 跳过（键/角已覆盖）
                    const double qiqj = charges_[i] * charges_[j];
                    if (std::fabs(qiqj) < 1e-12) continue;
                    const double scale = (d == 3) ? p_.elec_14_scale : 1.0;
                    elecs_.push_back({i, j, qiqj, scale});
                }
            }
        }
    }

    double natural_bond(int i, int j) const {
        for (const auto& b : bonds_) {
            if ((b.i == i && b.j == j) || (b.i == j && b.j == i)) return b.r0;
        }
        return r1(i) + r1(j);
    }

    // ---- 各分项能量 ----
    double angle_energy(const AngleP& a) const {
        const Vec3 u = pos_[a.i] - pos_[a.j];
        const Vec3 w = pos_[a.k] - pos_[a.j];
        const double lu = norm(u), lw = norm(w);
        if (lu < 1e-12 || lw < 1e-12) return 0.0;
        double c = dot(u, w) / (lu * lw);
        c = std::clamp(c, -1.0, 1.0);
        const double th = std::acos(c);
        if (a.linear) {
            const double dth = th - a.theta0;
            return 0.5 * a.K * dth * dth;
        }
        return a.K * (a.C0 + a.C1 * c + a.C2 * std::cos(2.0 * th));
    }

    double torsion_energy(const TorsionP& t) const {
        const double phi = dihedral(t.i, t.j, t.k, t.l);
        return 0.5 * t.V * (1.0 - t.kn * std::cos(t.n * phi));
    }

    double inversion_energy(const InversionP& iv) const {
        const Vec3 ua = normalized(pos_[iv.a] - pos_[iv.center]);
        const Vec3 ub = normalized(pos_[iv.b] - pos_[iv.center]);
        const Vec3 uc = normalized(pos_[iv.c] - pos_[iv.center]);
        const Vec3 s = ua + ub + uc;
        return iv.K * norm2(s);
    }

    double vdw_energy(const VdwP& v) const {
        const double r = norm(pos_[v.i] - pos_[v.j]);
        if (r < 1e-12) return 0.0;
        const double r6 = std::pow(v.x / r, 6);
        return v.scale * v.D * (r6 * r6 - 2.0 * r6);
    }

    double elec_energy(const ElecP& e) const {
        const double r = norm(pos_[e.i] - pos_[e.j]);
        if (r < 1e-12) return 0.0;
        return e.scale * kCoulomb * e.qiqj / r;
    }

    // ---- 各分项梯度 ----
    void angle_gradient(const AngleP& a, double* g) const {
        const Vec3 u = pos_[a.i] - pos_[a.j];
        const Vec3 w = pos_[a.k] - pos_[a.j];
        const double lu = norm(u), lw = norm(w);
        if (lu < 1e-12 || lw < 1e-12) return;
        const double c = std::clamp(dot(u, w) / (lu * lw), -1.0, 1.0);
        const double th = std::acos(c);
        const double sinth = std::sin(th);
        double dEdth;
        if (a.linear) {
            dEdth = a.K * (th - a.theta0);
        } else {
            dEdth = -a.K * sinth * (a.C1 + 4.0 * a.C2 * c);
        }
        if (std::fabs(sinth) < 1e-8) return;   // 共线退化，跳过（线性角另有 linear 项）
        const Vec3 du = (w / (lu * lw) - c * u / (lu * lu)) * (-1.0 / sinth);
        const Vec3 dw = (u / (lu * lw) - c * w / (lw * lw)) * (-1.0 / sinth);
        const Vec3 dj = -(du + dw);
        const Vec3 gi = du * dEdth, gk = dw * dEdth, gj = dj * dEdth;
        g[3 * a.i + 0] += gi.x; g[3 * a.i + 1] += gi.y; g[3 * a.i + 2] += gi.z;
        g[3 * a.k + 0] += gk.x; g[3 * a.k + 1] += gk.y; g[3 * a.k + 2] += gk.z;
        g[3 * a.j + 0] += gj.x; g[3 * a.j + 1] += gj.y; g[3 * a.j + 2] += gj.z;
    }

    void torsion_gradient(const TorsionP& t, double* g) const {
        // 用「投影法」自洽推导二面角梯度（与 dihedral() 同一约定）：
        //   â = rkj/L；u = rij - (rij·â)â；v = rkl - (rkl·â)â
        //   φ = atan2(S, C)，S = â·(u×v)，C = u·v
        const Vec3 rij = pos_[t.i] - pos_[t.j];
        const Vec3 rkj = pos_[t.k] - pos_[t.j];
        const Vec3 rkl = pos_[t.k] - pos_[t.l];
        const double L = norm(rkj);
        if (L < 1e-12) return;
        const Vec3 ah = rkj / L;
        const Vec3 u = rij - ah * dot(rij, ah);
        const Vec3 v = rkl - ah * dot(rkl, ah);
        const double S = dot(ah, cross(u, v));
        const double C = dot(u, v);
        const double denom = S * S + C * C;
        if (denom < 1e-20) return;
        const double phi = std::atan2(S, C);
        const double dEdphi = 0.5 * t.V * t.kn * t.n * std::sin(t.n * phi);

        // ∂φ/∂r_ij 与 ∂φ/∂r_kl（dS/dr_ij = v×â, dC/dr_ij = v；dS/dr_kl = â×u, dC/dr_kl = u）
        const Vec3 dphi_drij = (cross(v, ah) * C - v * S) * (1.0 / denom);
        const Vec3 dphi_drkl = (cross(ah, u) * C - u * S) * (1.0 / denom);

        // ∂φ/∂â（轴方向单位矢量），再投影回 ∂φ/∂r_kj = P·(∂φ/∂â)/L
        const Vec3 dS_dah = cross(u, v) - cross(v, ah) * dot(rij, ah) - cross(ah, u) * dot(rkl, ah);
        const Vec3 dC_dah = v * (-dot(rij, ah)) + u * (-dot(rkl, ah));
        const Vec3 dphi_dah = (dS_dah * C - dC_dah * S) * (1.0 / denom);
        const Vec3 dphi_drkj = (dphi_dah - ah * dot(dphi_dah, ah)) * (1.0 / L);

        // 链式法则：r_ij=p_i-p_j, r_kj=p_k-p_j, r_kl=p_k-p_l
        const Vec3 gi = dphi_drij;
        const Vec3 gl = dphi_drkl * (-1.0);
        const Vec3 gj = dphi_drij * (-1.0) - dphi_drkj;
        const Vec3 gk = dphi_drkj + dphi_drkl;
        auto add = [&](int idx, const Vec3& d) {
            g[3 * idx + 0] += d.x * dEdphi; g[3 * idx + 1] += d.y * dEdphi; g[3 * idx + 2] += d.z * dEdphi;
        };
        add(t.i, gi); add(t.j, gj); add(t.k, gk); add(t.l, gl);
    }

    void inversion_gradient(const InversionP& iv, double* g) const {
        const Vec3 va = pos_[iv.a] - pos_[iv.center];
        const Vec3 vb = pos_[iv.b] - pos_[iv.center];
        const Vec3 vc = pos_[iv.c] - pos_[iv.center];
        const double la = norm(va), lb = norm(vb), lc = norm(vc);
        if (la < 1e-12 || lb < 1e-12 || lc < 1e-12) return;
        const Vec3 ua = va / la, ub = vb / lb, uc = vc / lc;
        const Vec3 s = ua + ub + uc;
        const double fac = 2.0 * iv.K;
        // dE/dX = fac * s · dû/dX ;  dû/dX = (I - ûûᵀ)/|v|
        auto unit_grad = [&](const Vec3& v, const Vec3& u, double l, const Vec3& sdir, Vec3& out) {
            // out = fac * (I - u uᵀ)/l * sdir
            const Vec3 su = u * dot(sdir, u);
            out = (sdir - su) * (fac / l);
        };
        Vec3 ga, gb, gc;
        unit_grad(va, ua, la, s, ga);
        unit_grad(vb, ub, lb, s, gb);
        unit_grad(vc, uc, lc, s, gc);
        const Vec3 gc_center = -(ga + gb + gc);
        auto add = [&](int idx, const Vec3& d) {
            g[3 * idx + 0] += d.x; g[3 * idx + 1] += d.y; g[3 * idx + 2] += d.z;
        };
        add(iv.a, ga); add(iv.b, gb); add(iv.c, gc); add(iv.center, gc_center);
    }

    // 二面角（i-j-k-l），返回弧度。投影法约定（与 torsion_gradient 一致）：
    //   â = rkj/L；u = rij-(rij·â)â；v = rkl-(rkl·â)â；φ = atan2(â·(u×v), u·v)
    double dihedral(int i, int j, int k, int l) const {
        const Vec3 rij = pos_[i] - pos_[j];
        const Vec3 rkj = pos_[k] - pos_[j];
        const Vec3 rkl = pos_[k] - pos_[l];
        const double L = norm(rkj);
        if (L < 1e-12) return 0.0;
        const Vec3 ah = rkj / L;
        const Vec3 u = rij - ah * dot(rij, ah);
        const Vec3 v = rkl - ah * dot(rkl, ah);
        const double S = dot(ah, cross(u, v));
        const double C = dot(u, v);
        return std::atan2(S, C);
    }
};

// 便捷：一次算能量 + 梯度（内部现算）。
inline double uff_energy(const UffForceField& ff) { return ff.energy(); }

} // namespace ov::ff
