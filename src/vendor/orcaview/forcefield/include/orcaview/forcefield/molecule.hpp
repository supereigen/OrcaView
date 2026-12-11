// ORCA View v2 — 力场优化器（纯 C++20 头文件库，零外部依赖）
// molecule.hpp —— 分子/原子/键数据结构 + 向量几何 + .xyz 读写 + 键推断
//
// 本文件是「替代 RDKit MMFF/UFF 优化」的自研优化器的一部分。
// 命名空间 ov::ff，与项目其余 C++ 代码（src/geom 等）解耦，可单独测试。
#pragma once

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <limits>
#include <queue>
#include <sstream>
#include <string>
#include <vector>

#include "elements.hpp"

namespace ov::ff {

// ---------- 三维向量（尽量零抽象开销） ----------
struct Vec3 {
    double x = 0.0, y = 0.0, z = 0.0;
    constexpr Vec3() = default;
    constexpr Vec3(double x_, double y_, double z_) : x(x_), y(y_), z(z_) {}
    Vec3& operator+=(const Vec3& o) { x += o.x; y += o.y; z += o.z; return *this; }
    Vec3& operator-=(const Vec3& o) { x -= o.x; y -= o.y; z -= o.z; return *this; }
    Vec3& operator*=(double s) { x *= s; y *= s; z *= s; return *this; }
    Vec3& operator/=(double s) { x /= s; y /= s; z /= s; return *this; }
};

inline Vec3 operator+(Vec3 a, const Vec3& b) { a += b; return a; }
inline Vec3 operator-(Vec3 a, const Vec3& b) { a -= b; return a; }
inline Vec3 operator*(Vec3 a, double s) { a *= s; return a; }
inline Vec3 operator*(double s, Vec3 a) { a *= s; return a; }
inline Vec3 operator/(Vec3 a, double s) { a /= s; return a; }
inline Vec3 operator-(Vec3 a) { return {-a.x, -a.y, -a.z}; }

inline double dot(const Vec3& a, const Vec3& b) { return a.x * b.x + a.y * b.y + a.z * b.z; }
inline Vec3 cross(const Vec3& a, const Vec3& b) {
    return {a.y * b.z - a.z * b.y, a.z * b.x - a.x * b.z, a.x * b.y - a.y * b.x};
}
inline double norm(const Vec3& a) { return std::sqrt(dot(a, a)); }
inline double norm2(const Vec3& a) { return dot(a, a); }
inline Vec3 normalized(const Vec3& a) {
    const double n = norm(a);
    return n > 1e-12 ? a / n : Vec3{};
}

// ---------- 原子 / 键 / 分子 ----------
struct Atom {
    int Z = 0;              // 原子序数
    std::string symbol;     // 元素符号（冗余存储，方便输出）
    Vec3 pos;
};

struct Bond {
    int i = 0;
    int j = 0;
    double order = 1.0;     // 键级：1 单键 / 1.5 芳香 / 2 双键 / 3 三键
};

struct Molecule {
    std::vector<Atom> atoms;
    std::vector<Bond> bonds;
    int charge = 0;
    int multiplicity = 1;
    std::string name;

    // 邻接表
    std::vector<std::vector<int>> adjacency() const {
        std::vector<std::vector<int>> adj(atoms.size());
        for (const auto& b : bonds) {
            adj[b.i].push_back(b.j);
            adj[b.j].push_back(b.i);
        }
        return adj;
    }

    // 键级查询（含方向无关）；找不到返回 0（不相键连）
    double bond_order(int a, int b) const {
        for (const auto& bd : bonds) {
            if ((bd.i == a && bd.j == b) || (bd.i == b && bd.j == a)) return bd.order;
        }
        return 0.0;
    }
};

// 两个原子是否直接键连
inline bool are_bonded(const Molecule& m, int a, int b) {
    return m.bond_order(a, b) > 0.0;
}

// 键图上的最短距离（边数）；不相连返回 -1。
// 用于判定 1-2 / 1-3 / 1-4 / 更远的非键相互作用。
inline int graph_distance(const std::vector<std::vector<int>>& adj, int a, int b) {
    if (a == b) return 0;
    const int n = static_cast<int>(adj.size());
    std::vector<int> dist(n, -1);
    std::queue<int> q;
    dist[a] = 0;
    q.push(a);
    while (!q.empty()) {
        const int u = q.front();
        q.pop();
        for (int v : adj[u]) {
            if (dist[v] < 0) {
                dist[v] = dist[u] + 1;
                if (v == b) return dist[v];
                q.push(v);
            }
        }
    }
    return -1;
}

// 预计算全对键图距离（-1 = 不相连）；重原子体系 O(n*(n+m))，几百原子毫秒级。
inline std::vector<std::vector<int>> graph_distance_matrix(const Molecule& m) {
    const auto adj = m.adjacency();
    const int n = static_cast<int>(m.atoms.size());
    std::vector<std::vector<int>> d(n);
    for (int s = 0; s < n; ++s) {
        std::vector<int> dist(n, -1);
        std::queue<int> q;
        dist[s] = 0;
        q.push(s);
        while (!q.empty()) {
            const int u = q.front();
            q.pop();
            for (int v : adj[u]) {
                if (dist[v] < 0) { dist[v] = dist[u] + 1; q.push(v); }
            }
        }
        d[s] = std::move(dist);
    }
    return d;
}

// ---------- .xyz 读写 ----------
// 读多帧 .xyz 里的第 frame 帧（默认第 0 帧）；只取元素符号 + 坐标，不推断键。
inline Molecule read_xyz(const std::string& text, int frame = 0) {
    std::istringstream in(text);
    std::string line;
    Molecule mol;
    int natom = 0;
    int frames_seen = -1;
    while (std::getline(in, line)) {
        if (line.empty() || line[0] == '\r') continue;
        // 去除首尾空白
        auto trim = [](std::string s) {
            s.erase(0, s.find_first_not_of(" \t\r\n"));
            s.erase(s.find_last_not_of(" \t\r\n") + 1);
            return s;
        };
        line = trim(line);
        if (line.empty()) continue;
        // 尝试解析原子数行
        std::istringstream ls(line);
        if (ls >> natom) {
            if (frames_seen + 1 == frame) {
                // 读标题行
                std::getline(in, line);
                mol.name = trim(line);
                mol.atoms.reserve(natom);
                for (int i = 0; i < natom; ++i) {
                    if (!std::getline(in, line)) break;
                    std::istringstream as(line);
                    std::string sym;
                    double x, y, z;
                    if (as >> sym >> x >> y >> z) {
                        Atom a;
                        a.symbol = sym;
                        a.pos = {x, y, z};
                        a.Z = atomic_number(sym);   // 由符号回填原子序数（键推断/力场需要）
                        mol.atoms.push_back(a);
                    }
                }
                return mol;
            }
            ++frames_seen;
            std::getline(in, line); // 跳过标题
            for (int i = 0; i < natom; ++i) std::getline(in, line);
        }
    }
    return mol;
}

inline std::string write_xyz(const Molecule& m, const std::string& comment = "") {
    std::ostringstream out;
    out << m.atoms.size() << "\n";
    out << (comment.empty() ? m.name : comment) << "\n";
    for (const auto& a : m.atoms) {
        char buf[128];
        std::snprintf(buf, sizeof(buf), "%-3s %12.6f %12.6f %12.6f\n",
                      a.symbol.c_str(), a.pos.x, a.pos.y, a.pos.z);
        out << buf;
    }
    return out.str();
}

} // namespace ov::ff
