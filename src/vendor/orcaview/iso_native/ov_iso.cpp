// ORCA View — Native C++20 Isosurface, GTO Evaluation, EDT & Ambient Occlusion Engine (ov_iso.dll v1.0.6)
// Zero third-party dependencies, statically linked CRT (/MT).
// Algorithms:
//   1. 8x8x8 spatial block min/max acceleration + single-pass dual-phase (+level / -level) Marching Cubes
//   2. Exact 1D-interpolated central-difference & analytical GTO gradient normals at extracted vertices
//   3. Precomputed 1D axis tables + 16x16 dynamic tile-stealing separable GTO grid evaluator (single & batch)
//   4. Multi-threaded analytical GTO point gradients (\nabla \psi) with shell rcut^2 culling
//   5. Exact O(N) 3D parabolic-envelope Euclidean Distance Transform (EDT) for continuous SES narrow-band SDF
//   6. 3D spatial cell-list multi-threaded solid-angle ambient occlusion for orbitals & atomic skeletons

#include "mc_tables.hpp"

#include <algorithm>
#include <atomic>
#include <charconv>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <limits>
#include <thread>
#include <vector>

#ifdef _WIN32
#define OV_ISO_EXPORT extern "C" __declspec(dllexport)
#else
#define OV_ISO_EXPORT extern "C" __attribute__((visibility("default")))
#endif

#include "gaussian_field.hpp"

namespace {

inline float safe_val(float v) noexcept {
    return std::isfinite(v) ? v : 0.0f;
}

struct EdgeDesc {
    int8_t ox, oy, oz, axis;
};

constexpr EdgeDesc kEdgeDesc[12] = {
    {0, 0, 0, 0},  // 0: (0,0,0) -> (1,0,0)
    {1, 0, 0, 1},  // 1: (1,0,0) -> (1,1,0)
    {0, 1, 0, 0},  // 2: (0,1,0) -> (1,1,0)
    {0, 0, 0, 1},  // 3: (0,0,0) -> (0,1,0)
    {0, 0, 1, 0},  // 4: (0,0,1) -> (1,0,1)
    {1, 0, 1, 1},  // 5: (1,0,1) -> (1,1,1)
    {0, 1, 1, 0},  // 6: (0,1,1) -> (1,1,1)
    {0, 0, 1, 1},  // 7: (0,0,1) -> (0,1,1)
    {0, 0, 0, 2},  // 8: (0,0,0) -> (0,0,1)
    {1, 0, 0, 2},  // 9: (1,0,0) -> (1,0,1)
    {1, 1, 0, 2},  // 10: (1,1,0) -> (1,1,1)
    {0, 1, 0, 2},  // 11: (0,1,0) -> (0,1,1)
};

class EdgeHashMap {
public:
    static constexpr uint64_t kEmpty = ~uint64_t(0);

    explicit EdgeHashMap(size_t initial_pow2 = 4096) {
        size_t cap = 64;
        while (cap < initial_pow2) cap <<= 1;
        keys_.assign(cap, kEmpty);
        vals_.assign(cap, 0);
        mask_ = cap - 1;
        size_ = 0;
    }

    inline uint32_t get_or_insert(uint64_t key, uint32_t new_idx, bool& inserted) {
        if ((size_ + 1) * 10 >= keys_.size() * 7) {
            rehash(keys_.size() * 2);
        }
        size_t slot = hash64(key) & mask_;
        while (true) {
            uint64_t k = keys_[slot];
            if (k == key) {
                inserted = false;
                return vals_[slot];
            }
            if (k == kEmpty) {
                keys_[slot] = key;
                vals_[slot] = new_idx;
                ++size_;
                inserted = true;
                return new_idx;
            }
            slot = (slot + 1) & mask_;
        }
    }

private:
    static inline size_t hash64(uint64_t x) noexcept {
        x ^= x >> 30;
        x *= 0xbf58476d1ce4e5b9ULL;
        x ^= x >> 27;
        x *= 0x94d049bb133111ebULL;
        x ^= x >> 31;
        return static_cast<size_t>(x);
    }

    void rehash(size_t new_cap) {
        std::vector<uint64_t> old_k = std::move(keys_);
        std::vector<uint32_t> old_v = std::move(vals_);
        keys_.assign(new_cap, kEmpty);
        vals_.assign(new_cap, 0);
        mask_ = new_cap - 1;
        for (size_t i = 0; i < old_k.size(); ++i) {
            uint64_t k = old_k[i];
            if (k != kEmpty) {
                size_t slot = hash64(k) & mask_;
                while (keys_[slot] != kEmpty) {
                    slot = (slot + 1) & mask_;
                }
                keys_[slot] = k;
                vals_[slot] = old_v[i];
            }
        }
    }

    std::vector<uint64_t> keys_;
    std::vector<uint32_t> vals_;
    size_t mask_ = 0;
    size_t size_ = 0;
};

bool invert3x3(const double A[9], double invA[9]) noexcept {
    const double a00 = A[0], a01 = A[1], a02 = A[2];
    const double a10 = A[3], a11 = A[4], a12 = A[5];
    const double a20 = A[6], a21 = A[7], a22 = A[8];

    const double c00 =  (a11 * a22 - a12 * a21);
    const double c01 = -(a10 * a22 - a12 * a20);
    const double c02 =  (a10 * a21 - a11 * a20);

    const double c10 = -(a01 * a22 - a02 * a21);
    const double c11 =  (a00 * a22 - a02 * a20);
    const double c12 = -(a00 * a21 - a01 * a20);

    const double c20 =  (a01 * a12 - a02 * a11);
    const double c21 = -(a00 * a12 - a02 * a10);
    const double c22 =  (a00 * a11 - a01 * a10);

    const double det = a00 * c00 + a01 * c01 + a02 * c02;
    if (!std::isfinite(det) || std::fabs(det) < 1e-18) {
        return false;
    }
    const double idet = 1.0 / det;
    invA[0] = c00 * idet; invA[1] = c10 * idet; invA[2] = c20 * idet;
    invA[3] = c01 * idet; invA[4] = c11 * idet; invA[5] = c21 * idet;
    invA[6] = c02 * idet; invA[7] = c12 * idet; invA[8] = c22 * idet;
    return true;
}

inline void grad_at_node(
    const float* values,
    int nx, int ny, int nz,
    size_t sy, size_t sx,
    int i, int j, int k,
    double& gx, double& gy, double& gz
) noexcept {
    const size_t base = static_cast<size_t>(i) * sx + static_cast<size_t>(j) * sy + static_cast<size_t>(k);
    if (i == 0) {
        gx = static_cast<double>(safe_val(values[base + sx]) - safe_val(values[base]));
    } else if (i == nx - 1) {
        gx = static_cast<double>(safe_val(values[base]) - safe_val(values[base - sx]));
    } else {
        gx = 0.5 * static_cast<double>(safe_val(values[base + sx]) - safe_val(values[base - sx]));
    }

    if (j == 0) {
        gy = static_cast<double>(safe_val(values[base + sy]) - safe_val(values[base]));
    } else if (j == ny - 1) {
        gy = static_cast<double>(safe_val(values[base]) - safe_val(values[base - sy]));
    } else {
        gy = 0.5 * static_cast<double>(safe_val(values[base + sy]) - safe_val(values[base - sy]));
    }

    if (k == 0) {
        gz = static_cast<double>(safe_val(values[base + 1]) - safe_val(values[base]));
    } else if (k == nz - 1) {
        gz = static_cast<double>(safe_val(values[base]) - safe_val(values[base - 1]));
    } else {
        gz = 0.5 * static_cast<double>(safe_val(values[base + 1]) - safe_val(values[base - 1]));
    }
}

} // namespace

struct OvIsoMesh {
    int32_t n_verts;
    int32_t n_faces;
    float* vertices;      // n_verts * 3 (world Angstrom)
    uint32_t* faces;      // n_faces * 3 (outward CCW)
    float* vert_normals;  // n_verts * 3 (unit outward gradient normals)
    float* face_normals;  // n_faces * 9 (optional; nullptr in compact v102 dual-phase path)

    std::vector<float> v_buf;
    std::vector<uint32_t> f_buf;
    std::vector<float> vn_buf;
    std::vector<float> fn_buf;
};

namespace {

OvIsoMesh* make_empty_mesh() {
    auto* mesh = new OvIsoMesh();
    mesh->n_verts = 0;
    mesh->n_faces = 0;
    mesh->vertices = nullptr;
    mesh->faces = nullptr;
    mesh->vert_normals = nullptr;
    mesh->face_normals = nullptr;
    return mesh;
}

void finalize_mesh(OvIsoMesh* mesh, bool build_face_normals) {
    const size_t n_verts = mesh->v_buf.size() / 3;
    const size_t n_faces = mesh->f_buf.size() / 3;
    if (build_face_normals && n_faces > 0) {
        mesh->fn_buf.resize(n_faces * 9);
        for (size_t f = 0; f < n_faces; ++f) {
            const uint32_t i0 = mesh->f_buf[3 * f];
            const uint32_t i1 = mesh->f_buf[3 * f + 1];
            const uint32_t i2 = mesh->f_buf[3 * f + 2];
            float* dst = &mesh->fn_buf[9 * f];
            std::memcpy(dst,     &mesh->vn_buf[3 * i0], 3 * sizeof(float));
            std::memcpy(dst + 3, &mesh->vn_buf[3 * i1], 3 * sizeof(float));
            std::memcpy(dst + 6, &mesh->vn_buf[3 * i2], 3 * sizeof(float));
        }
        mesh->face_normals = mesh->fn_buf.data();
    } else {
        mesh->face_normals = nullptr;
    }
    mesh->n_verts = static_cast<int32_t>(n_verts);
    mesh->n_faces = static_cast<int32_t>(n_faces);
    mesh->vertices = n_verts ? mesh->v_buf.data() : nullptr;
    mesh->faces = n_faces ? mesh->f_buf.data() : nullptr;
    mesh->vert_normals = n_verts ? mesh->vn_buf.data() : nullptr;
}

inline uint32_t get_or_create_mc_vertex(
    const float* values,
    int nx, int ny, int nz,
    size_t sy, size_t sx,
    int ix, int iy, int iz,
    int edge_id,
    float sgn,
    double n_dir,
    float level,
    const double origin[3],
    const double axes[9],
    const double invA[9],
    EdgeHashMap& edge_map,
    OvIsoMesh* mesh
) {
    const EdgeDesc& ed = kEdgeDesc[edge_id];
    const int gx = ix + ed.ox;
    const int gy = iy + ed.oy;
    const int gz = iz + ed.oz;
    const int axis = ed.axis;
    const uint64_t key =
        ((static_cast<uint64_t>(gx) * static_cast<uint64_t>(ny) + static_cast<uint64_t>(gy)) *
             static_cast<uint64_t>(nz) +
         static_cast<uint64_t>(gz)) *
            3ULL +
        static_cast<uint64_t>(axis);

    const uint32_t cand_idx = static_cast<uint32_t>(mesh->v_buf.size() / 3);
    bool inserted = false;
    const uint32_t vid = edge_map.get_or_insert(key, cand_idx, inserted);
    if (!inserted) {
        return vid;
    }

    const int bx = gx + (axis == 0 ? 1 : 0);
    const int by = gy + (axis == 1 ? 1 : 0);
    const int bz = gz + (axis == 2 ? 1 : 0);

    const size_t ia = static_cast<size_t>(gx) * sx + static_cast<size_t>(gy) * sy + static_cast<size_t>(gz);
    const size_t ib = static_cast<size_t>(bx) * sx + static_cast<size_t>(by) * sy + static_cast<size_t>(bz);
    const double va = static_cast<double>(sgn) * static_cast<double>(safe_val(values[ia]));
    const double vb = static_cast<double>(sgn) * static_cast<double>(safe_val(values[ib]));
    const double denom = vb - va;
    double t = (std::fabs(denom) > 1e-30) ? ((static_cast<double>(level) - va) / denom) : 0.5;
    if (!std::isfinite(t)) t = 0.5;
    if (t < 0.0) t = 0.0;
    if (t > 1.0) t = 1.0;

    const double fx = static_cast<double>(gx) + (axis == 0 ? t : 0.0);
    const double fy = static_cast<double>(gy) + (axis == 1 ? t : 0.0);
    const double fz = static_cast<double>(gz) + (axis == 2 ? t : 0.0);

    const double wx = origin[0] + fx * axes[0] + fy * axes[3] + fz * axes[6];
    const double wy = origin[1] + fx * axes[1] + fy * axes[4] + fz * axes[7];
    const double wz = origin[2] + fx * axes[2] + fy * axes[5] + fz * axes[8];
    mesh->v_buf.push_back(static_cast<float>(wx));
    mesh->v_buf.push_back(static_cast<float>(wy));
    mesh->v_buf.push_back(static_cast<float>(wz));

    double gax, gay, gaz, gbx, gby, gbz;
    grad_at_node(values, nx, ny, nz, sy, sx, gx, gy, gz, gax, gay, gaz);
    grad_at_node(values, nx, ny, nz, sy, sx, bx, by, bz, gbx, gby, gbz);
    const double omt = 1.0 - t;
    const double gix = omt * gax + t * gbx;
    const double giy = omt * gay + t * gby;
    const double giz = omt * gaz + t * gbz;

    double gwx = (invA[0] * gix + invA[1] * giy + invA[2] * giz) * n_dir;
    double gwy = (invA[3] * gix + invA[4] * giy + invA[5] * giz) * n_dir;
    double gwz = (invA[6] * gix + invA[7] * giy + invA[8] * giz) * n_dir;
    const double gn = std::sqrt(gwx * gwx + gwy * gwy + gwz * gwz);
    if (gn > 1e-12) {
        const double inv_gn = 1.0 / gn;
        gwx *= inv_gn;
        gwy *= inv_gn;
        gwz *= inv_gn;
    } else {
        gwx = 0.0;
        gwy = 0.0;
        gwz = 1.0;
    }
    mesh->vn_buf.push_back(static_cast<float>(gwx));
    mesh->vn_buf.push_back(static_cast<float>(gwy));
    mesh->vn_buf.push_back(static_cast<float>(gwz));
    return vid;
}

inline void emit_mc_cell_triangles(
    const float* values,
    int nx, int ny, int nz,
    size_t sy, size_t sx,
    int ix, int iy, int iz,
    uint32_t cube_idx,
    float sgn,
    double n_dir,
    float level,
    const double origin[3],
    const double axes[9],
    const double invA[9],
    EdgeHashMap& edge_map,
    OvIsoMesh* mesh
) {
    const uint16_t eflags = ov::iso::kEdgeTable[cube_idx];
    if (eflags == 0) return;

    uint32_t edge_v[12];
    for (int e = 0; e < 12; ++e) {
        if (eflags & (1u << e)) {
            edge_v[e] = get_or_create_mc_vertex(
                values, nx, ny, nz, sy, sx, ix, iy, iz, e,
                sgn, n_dir, level, origin, axes, invA, edge_map, mesh
            );
        }
    }

    const int8_t* tris = ov::iso::kTriTable[cube_idx];
    for (int t = 0; tris[t] != -1; t += 3) {
        uint32_t i0 = edge_v[tris[t]];
        uint32_t i1 = edge_v[tris[t + 1]];
        uint32_t i2 = edge_v[tris[t + 2]];
        if (i0 == i1 || i1 == i2 || i2 == i0) continue;

        const float* p0 = &mesh->v_buf[3 * i0];
        const float* p1 = &mesh->v_buf[3 * i1];
        const float* p2 = &mesh->v_buf[3 * i2];
        const float e1x = p1[0] - p0[0], e1y = p1[1] - p0[1], e1z = p1[2] - p0[2];
        const float e2x = p2[0] - p0[0], e2y = p2[1] - p0[1], e2z = p2[2] - p0[2];
        const float crx = e1y * e2z - e1z * e2y;
        const float cry = e1z * e2x - e1x * e2z;
        const float crz = e1x * e2y - e1y * e2x;

        const float* n0 = &mesh->vn_buf[3 * i0];
        const float* n1 = &mesh->vn_buf[3 * i1];
        const float* n2 = &mesh->vn_buf[3 * i2];
        const float dot_n =
            crx * (n0[0] + n1[0] + n2[0]) +
            cry * (n0[1] + n1[1] + n2[1]) +
            crz * (n0[2] + n1[2] + n2[2]);
        if (dot_n < 0.0f) {
            std::swap(i1, i2);
        }
        mesh->f_buf.push_back(i0);
        mesh->f_buf.push_back(i1);
        mesh->f_buf.push_back(i2);
    }
}

inline void compute_block_extrema(
    const float* values,
    size_t sy, size_t sx,
    int x0, int x1,
    int y0, int y1,
    int z0, int z1,
    float& out_min,
    float& out_max
) noexcept {
    float bmin = std::numeric_limits<float>::infinity();
    float bmax = -std::numeric_limits<float>::infinity();
    for (int x = x0; x <= x1; ++x) {
        const size_t xoff = static_cast<size_t>(x) * sx;
        for (int y = y0; y <= y1; ++y) {
            const float* row = values + xoff + static_cast<size_t>(y) * sy;
            for (int z = z0; z <= z1; ++z) {
                const float v = safe_val(row[z]);
                if (v < bmin) bmin = v;
                if (v > bmax) bmax = v;
            }
        }
    }
    out_min = bmin;
    out_max = bmax;
}

} // namespace

// Return the number of distinct AO records. The lexical grammar is deliberately
// narrower than strtod: no hexadecimal floats, locale commas, NaNs or infinities.
// One block is one MO, so validation uses O(nbf) scratch, independent of indices.
OV_ISO_EXPORT int ov_molden_vector(const char* p, size_t n, int nbf, double* out) noexcept {
    if (!p || !out || nbf <= 0) return -1;
    try {
        const char* end = p + n;
        std::vector<unsigned char> seen(static_cast<size_t>(nbf), 0);
        int rows = 0;
        auto blank = [](char c) { return c == ' ' || c == '\t'; };
        while (p < end) {
            while (p < end && (blank(*p) || *p == '\n' || *p == '\r')) ++p;
            if (p == end) break;
            unsigned id = 0;
            auto index = std::from_chars(p, end, id);
            if (index.ec != std::errc{} || id == 0 || id > static_cast<unsigned>(nbf)
                || index.ptr == end || !blank(*index.ptr) || seen[id-1]) return -1;
            seen[id-1] = 1;
            p = index.ptr;
            while (p < end && blank(*p)) ++p;
            if (p == end) return -1;
            if (*p == '+') {
                ++p;
                if (p == end || *p == '-') return -1;
            }
            double value;
            auto parsed = std::from_chars(p, end, value, std::chars_format::general);
            if (parsed.ec != std::errc{} || !std::isfinite(value)) return -1;
            p = parsed.ptr;
            while (p < end && blank(*p)) ++p;
            if (p < end && *p != '\r' && *p != '\n') return -1;
            out[id-1] = value;
            ++rows;
        }
        return rows;
    } catch (...) { return -1; }
}

OV_ISO_EXPORT int ov_iso_version(void) {
    return 106;  // quartic MO grids and analytic gradients
}

OV_ISO_EXPORT int ov_build_block_minmax(
    const float* values,
    int nx, int ny, int nz,
    float* out_min,
    float* out_max
) {
    if (!values || !out_min || !out_max || nx < 2 || ny < 2 || nz < 2) {
        return -1;
    }
    const int nbx = (nx - 1 + 7) / 8;
    const int nby = (ny - 1 + 7) / 8;
    const int nbz = (nz - 1 + 7) / 8;
    const size_t sy = static_cast<size_t>(nz);
    const size_t sx = static_cast<size_t>(ny) * sy;

    auto worker = [&](int bx0, int bx1) {
        for (int bx = bx0; bx < bx1; ++bx) {
            const int x0 = bx * 8;
            const int x1 = std::min(x0 + 8, nx - 1);  // inclusive: covers high corners ix+1
            for (int by = 0; by < nby; ++by) {
                const int y0 = by * 8;
                const int y1 = std::min(y0 + 8, ny - 1);
                for (int bz = 0; bz < nbz; ++bz) {
                    const int z0 = bz * 8;
                    const int z1 = std::min(z0 + 8, nz - 1);
                    float bmin, bmax;
                    compute_block_extrema(values, sy, sx, x0, x1, y0, y1, z0, z1, bmin, bmax);
                    const size_t bi = (static_cast<size_t>(bx) * nby + by) * nbz + bz;
                    out_min[bi] = bmin;
                    out_max[bi] = bmax;
                }
            }
        }
    };

    const unsigned hw = std::max(1u, std::min(8u, std::thread::hardware_concurrency()));
    if (nbx < 4 || hw <= 1 || static_cast<size_t>(nx) * ny * nz < 262144) {
        worker(0, nbx);
    } else {
        const int nw = std::min(nbx, static_cast<int>(hw));
        std::vector<std::thread> threads;
        threads.reserve(static_cast<size_t>(nw));
        const int chunk = (nbx + nw - 1) / nw;
        for (int t = 0; t < nw; ++t) {
            const int b0 = t * chunk;
            const int b1 = std::min(nbx, b0 + chunk);
            if (b0 < b1) threads.emplace_back(worker, b0, b1);
        }
        for (auto& th : threads) th.join();
    }
    return 0;
}

OV_ISO_EXPORT OvIsoMesh* ov_extract_isosurface(
    const float* values,
    int nx, int ny, int nz,
    const float* block_min,
    const float* block_max,
    float level,
    int sign,
    const double origin[3],
    const double axes[9]
) {
    if (!values || !origin || !axes || nx < 2 || ny < 2 || nz < 2 ||
        !std::isfinite(level) || level <= 0.0f || (sign != 1 && sign != -1)) {
        return nullptr;
    }

    double invA[9];
    if (!invert3x3(axes, invA)) {
        return nullptr;
    }

    auto* mesh = make_empty_mesh();
    const float sgn = (sign > 0) ? 1.0f : -1.0f;
    const double n_dir = (sign > 0) ? -1.0 : 1.0;

    const int nbx = (nx - 1 + 7) / 8;
    const int nby = (ny - 1 + 7) / 8;
    const int nbz = (nz - 1 + 7) / 8;
    const size_t sy = static_cast<size_t>(nz);
    const size_t sx = static_cast<size_t>(ny) * sy;

    mesh->v_buf.reserve(4096 * 3);
    mesh->vn_buf.reserve(4096 * 3);
    mesh->f_buf.reserve(8192 * 3);
    EdgeHashMap edge_map(8192);

    for (int bx = 0; bx < nbx; ++bx) {
        const int x0 = bx * 8;
        const int x1 = std::min(x0 + 8, nx - 1);
        for (int by = 0; by < nby; ++by) {
            const int y0 = by * 8;
            const int y1 = std::min(y0 + 8, ny - 1);
            for (int bz = 0; bz < nbz; ++bz) {
                const int z0 = bz * 8;
                const int z1 = std::min(z0 + 8, nz - 1);
                float bmin, bmax;
                if (block_min && block_max) {
                    const size_t bi = (static_cast<size_t>(bx) * nby + by) * nbz + bz;
                    bmin = block_min[bi];
                    bmax = block_max[bi];
                } else {
                    compute_block_extrema(values, sy, sx, x0, x1, y0, y1, z0, z1, bmin, bmax);
                }
                if (sign > 0) {
                    if (bmax < level || bmin >= level) continue;
                } else {
                    if (bmin > -level || bmax <= -level) continue;
                }

                for (int ix = x0; ix < x1; ++ix) {
                    const size_t x_off0 = static_cast<size_t>(ix) * sx;
                    const size_t x_off1 = x_off0 + sx;
                    for (int iy = y0; iy < y1; ++iy) {
                        const size_t r00 = x_off0 + static_cast<size_t>(iy) * sy;
                        const size_t r10 = x_off1 + static_cast<size_t>(iy) * sy;
                        const size_t r01 = r00 + sy;
                        const size_t r11 = r10 + sy;
                        for (int iz = z0; iz < z1; ++iz) {
                            const float v0 = sgn * safe_val(values[r00 + iz]);
                            const float v1 = sgn * safe_val(values[r10 + iz]);
                            const float v2 = sgn * safe_val(values[r11 + iz]);
                            const float v3 = sgn * safe_val(values[r01 + iz]);
                            const float v4 = sgn * safe_val(values[r00 + iz + 1]);
                            const float v5 = sgn * safe_val(values[r10 + iz + 1]);
                            const float v6 = sgn * safe_val(values[r11 + iz + 1]);
                            const float v7 = sgn * safe_val(values[r01 + iz + 1]);

                            uint32_t cube_idx = 0;
                            if (v0 < level) cube_idx |= 1u;
                            if (v1 < level) cube_idx |= 2u;
                            if (v2 < level) cube_idx |= 4u;
                            if (v3 < level) cube_idx |= 8u;
                            if (v4 < level) cube_idx |= 16u;
                            if (v5 < level) cube_idx |= 32u;
                            if (v6 < level) cube_idx |= 64u;
                            if (v7 < level) cube_idx |= 128u;
                            if (ov::iso::kEdgeTable[cube_idx] == 0) continue;

                            emit_mc_cell_triangles(
                                values, nx, ny, nz, sy, sx, ix, iy, iz, cube_idx,
                                sgn, n_dir, level, origin, axes, invA, edge_map, mesh
                            );
                        }
                    }
                }
            }
        }
    }

    finalize_mesh(mesh, /*build_face_normals=*/true);
    return mesh;
}

OV_ISO_EXPORT int ov_extract_both_isosurfaces(
    const float* values,
    int nx, int ny, int nz,
    const float* block_min,
    const float* block_max,
    float level,
    const double origin[3],
    const double axes[9],
    OvIsoMesh** out_pos,
    OvIsoMesh** out_neg
) {
    if (!values || !origin || !axes || !out_pos || !out_neg ||
        nx < 2 || ny < 2 || nz < 2 || !std::isfinite(level) || level <= 0.0f) {
        return -1;
    }

    double invA[9];
    if (!invert3x3(axes, invA)) {
        return -1;
    }

    auto* mesh_pos = make_empty_mesh();
    auto* mesh_neg = make_empty_mesh();
    mesh_pos->v_buf.reserve(4096 * 3);
    mesh_pos->vn_buf.reserve(4096 * 3);
    mesh_pos->f_buf.reserve(8192 * 3);
    mesh_neg->v_buf.reserve(4096 * 3);
    mesh_neg->vn_buf.reserve(4096 * 3);
    mesh_neg->f_buf.reserve(8192 * 3);

    EdgeHashMap edge_map_pos(8192);
    EdgeHashMap edge_map_neg(8192);

    const int nbx = (nx - 1 + 7) / 8;
    const int nby = (ny - 1 + 7) / 8;
    const int nbz = (nz - 1 + 7) / 8;
    const size_t sy = static_cast<size_t>(nz);
    const size_t sx = static_cast<size_t>(ny) * sy;

    for (int bx = 0; bx < nbx; ++bx) {
        const int x0 = bx * 8;
        const int x1 = std::min(x0 + 8, nx - 1);
        for (int by = 0; by < nby; ++by) {
            const int y0 = by * 8;
            const int y1 = std::min(y0 + 8, ny - 1);
            for (int bz = 0; bz < nbz; ++bz) {
                const int z0 = bz * 8;
                const int z1 = std::min(z0 + 8, nz - 1);
                float bmin, bmax;
                if (block_min && block_max) {
                    const size_t bi = (static_cast<size_t>(bx) * nby + by) * nbz + bz;
                    bmin = block_min[bi];
                    bmax = block_max[bi];
                } else {
                    compute_block_extrema(values, sy, sx, x0, x1, y0, y1, z0, z1, bmin, bmax);
                }

                const bool do_pos = (bmax >= level && bmin < level);
                const bool do_neg = (bmin <= -level && bmax > -level);
                if (!do_pos && !do_neg) continue;

                for (int ix = x0; ix < x1; ++ix) {
                    const size_t x_off0 = static_cast<size_t>(ix) * sx;
                    const size_t x_off1 = x_off0 + sx;
                    for (int iy = y0; iy < y1; ++iy) {
                        const size_t r00 = x_off0 + static_cast<size_t>(iy) * sy;
                        const size_t r10 = x_off1 + static_cast<size_t>(iy) * sy;
                        const size_t r01 = r00 + sy;
                        const size_t r11 = r10 + sy;
                        for (int iz = z0; iz < z1; ++iz) {
                            const float v0 = safe_val(values[r00 + iz]);
                            const float v1 = safe_val(values[r10 + iz]);
                            const float v2 = safe_val(values[r11 + iz]);
                            const float v3 = safe_val(values[r01 + iz]);
                            const float v4 = safe_val(values[r00 + iz + 1]);
                            const float v5 = safe_val(values[r10 + iz + 1]);
                            const float v6 = safe_val(values[r11 + iz + 1]);
                            const float v7 = safe_val(values[r01 + iz + 1]);

                            if (do_pos) {
                                uint32_t cpos = 0;
                                if (v0 < level) cpos |= 1u;
                                if (v1 < level) cpos |= 2u;
                                if (v2 < level) cpos |= 4u;
                                if (v3 < level) cpos |= 8u;
                                if (v4 < level) cpos |= 16u;
                                if (v5 < level) cpos |= 32u;
                                if (v6 < level) cpos |= 64u;
                                if (v7 < level) cpos |= 128u;
                                if (ov::iso::kEdgeTable[cpos] != 0) {
                                    emit_mc_cell_triangles(
                                        values, nx, ny, nz, sy, sx, ix, iy, iz, cpos,
                                        1.0f, -1.0, level, origin, axes, invA, edge_map_pos, mesh_pos
                                    );
                                }
                            }
                            if (do_neg) {
                                uint32_t cneg = 0;
                                if (-v0 < level) cneg |= 1u;
                                if (-v1 < level) cneg |= 2u;
                                if (-v2 < level) cneg |= 4u;
                                if (-v3 < level) cneg |= 8u;
                                if (-v4 < level) cneg |= 16u;
                                if (-v5 < level) cneg |= 32u;
                                if (-v6 < level) cneg |= 64u;
                                if (-v7 < level) cneg |= 128u;
                                if (ov::iso::kEdgeTable[cneg] != 0) {
                                    emit_mc_cell_triangles(
                                        values, nx, ny, nz, sy, sx, ix, iy, iz, cneg,
                                        -1.0f, 1.0, level, origin, axes, invA, edge_map_neg, mesh_neg
                                    );
                                }
                            }
                        }
                    }
                }
            }
        }
    }

    // Compact vertex-normal output only (no 9*n_faces face_normals expansion)
    finalize_mesh(mesh_pos, /*build_face_normals=*/false);
    finalize_mesh(mesh_neg, /*build_face_normals=*/false);
    *out_pos = mesh_pos;
    *out_neg = mesh_neg;
    return 0;
}

OV_ISO_EXPORT void ov_free_mesh(OvIsoMesh* mesh) {
    delete mesh;
}

OV_ISO_EXPORT int ov_compute_orbital_ao(
    int n_verts,
    const float* verts,
    const float* vert_normals,
    int n_occ,
    const float* occ_centers,
    const float* occ_r2,
    float strength,
    float* out_ao
) {
    if (n_verts <= 0 || !verts || !vert_normals || !out_ao) {
        return -1;
    }
    if (n_occ <= 0 || !occ_centers || !occ_r2 || strength <= 0.0f) {
        std::fill(out_ao, out_ao + n_verts, 1.0f);
        return 0;
    }
    const float st = std::max(0.0f, std::min(0.75f, strength));

    auto worker = [&](int i0, int i1) {
        for (int i = i0; i < i1; ++i) {
            const size_t bi = 3 * static_cast<size_t>(i);
            const float vx = verts[bi];
            const float vy = verts[bi + 1];
            const float vz = verts[bi + 2];
            const float nx = vert_normals[bi];
            const float ny = vert_normals[bi + 1];
            const float nz = vert_normals[bi + 2];
            float sum = 0.0f;
            for (int j = 0; j < n_occ; ++j) {
                const size_t bj = 3 * static_cast<size_t>(j);
                const float dx = occ_centers[bj]     - vx;
                const float dy = occ_centers[bj + 1] - vy;
                const float dz = occ_centers[bj + 2] - vz;
                const float dot = dx * nx + dy * ny + dz * nz;
                if (dot > 0.0f) {
                    const float d2 = dx * dx + dy * dy + dz * dz + 0.06f;
                    const float inv_d = 1.0f / std::sqrt(d2);
                    const float cos_t = dot * inv_d;
                    float ratio = occ_r2[j] / d2;
                    if (ratio > 0.85f) ratio = 0.85f;
                    sum += cos_t * ratio;
                }
            }
            float occ = sum * 0.28f;
            if (occ > 1.0f) occ = 1.0f;
            out_ao[i] = 1.0f - st * occ;
        }
    };

    const unsigned hw = std::max(1u, std::min(8u, std::thread::hardware_concurrency()));
    if (n_verts < 8192 || hw <= 1) {
        worker(0, n_verts);
    } else {
        std::vector<std::thread> threads;
        threads.reserve(hw);
        const int chunk = (n_verts + static_cast<int>(hw) - 1) / static_cast<int>(hw);
        for (unsigned t = 0; t < hw; ++t) {
            const int s0 = static_cast<int>(t) * chunk;
            const int s1 = std::min(n_verts, s0 + chunk);
            if (s0 < s1) {
                threads.emplace_back(worker, s0, s1);
            }
        }
        for (auto& th : threads) th.join();
    }
    return 0;
}

namespace {

struct PrecompShell {
    int l;
    int gx0, gx1, gy0, gy1, gz0, gz1;
    int lx, ly, lz;
    int p0, np;
    const float* poly;  // n_mos * stride
    std::vector<float> dx, dy, dz;
    std::vector<float> ex, ey, ez;
    std::vector<int> pz0, pz1;
};

int eval_mo_grid_core(
    int nx, int ny, int nz,
    const double* ax_x,
    const double* ax_y,
    const double* ax_z,
    int n_shells,
    int n_mos,
    const int32_t* sh_l,
    const double* sh_center,
    const int32_t* sh_bbox,
    const int32_t* sh_prim_off,
    const float* sh_poly,     // length n_shells * n_mos * stride
    const float* prim_alpha,
    const float* prim_cl,
    const int32_t* prim_bbox,
    int n_threads,
    float* out_values           // length n_mos * nx * ny * nz
) {
    if (!ax_x || !ax_y || !ax_z || !out_values || nx <= 0 || ny <= 0 || nz <= 0 || n_mos <= 0) {
        return -1;
    }
    const size_t sy = static_cast<size_t>(nz);
    const size_t sx = static_cast<size_t>(ny) * sy;
    const size_t total = static_cast<size_t>(nx) * sx;
    if (n_shells <= 0) {
        std::memset(out_values, 0, static_cast<size_t>(n_mos) * total * sizeof(float));
        return 0;
    }

    const int stride = std::find(sh_l, sh_l + n_shells, 4) == sh_l + n_shells ? 10 : 15;
    // Step 1: Precompute read-only 1D shell axis tables once (eliminates redundant std::exp across tiles)
    std::vector<PrecompShell> shells;
    shells.reserve(static_cast<size_t>(n_shells));
    for (int s = 0; s < n_shells; ++s) {
        const int* sb = sh_bbox + 6 * s;
        const int gx0 = std::max(0, sb[0]);
        const int gx1 = std::min(nx, sb[1]);
        const int gy0 = std::max(0, sb[2]);
        const int gy1 = std::min(ny, sb[3]);
        const int gz0 = std::max(0, sb[4]);
        const int gz1 = std::min(nz, sb[5]);
        if (gx0 >= gx1 || gy0 >= gy1 || gz0 >= gz1) continue;

        const int p0 = sh_prim_off[s];
        const int p1 = sh_prim_off[s + 1];
        const int np = p1 - p0;
        if (np <= 0) continue;

        const float* poly_s = sh_poly + static_cast<size_t>(s) * n_mos * stride;
        bool has_poly = false;
        for (int idx_p = 0; idx_p < n_mos * stride; ++idx_p) {
            if (poly_s[idx_p] != 0.0f) {
                has_poly = true;
                break;
            }
        }
        if (!has_poly) continue;

        PrecompShell ps;
        ps.l = sh_l[s];
        ps.gx0 = gx0; ps.gx1 = gx1;
        ps.gy0 = gy0; ps.gy1 = gy1;
        ps.gz0 = gz0; ps.gz1 = gz1;
        ps.lx = gx1 - gx0;
        ps.ly = gy1 - gy0;
        ps.lz = gz1 - gz0;
        ps.p0 = p0;
        ps.np = np;
        ps.poly = poly_s;

        const double cx = sh_center[3 * s];
        const double cy = sh_center[3 * s + 1];
        const double cz = sh_center[3 * s + 2];

        ps.dx.resize(static_cast<size_t>(ps.lx));
        ps.dy.resize(static_cast<size_t>(ps.ly));
        ps.dz.resize(static_cast<size_t>(ps.lz));
        for (int i = 0; i < ps.lx; ++i) ps.dx[i] = static_cast<float>(ax_x[gx0 + i] - cx);
        for (int j = 0; j < ps.ly; ++j) ps.dy[j] = static_cast<float>(ax_y[gy0 + j] - cy);
        for (int k = 0; k < ps.lz; ++k) ps.dz[k] = static_cast<float>(ax_z[gz0 + k] - cz);

        ps.ex.assign(static_cast<size_t>(np) * ps.lx, 0.0f);
        ps.ey.assign(static_cast<size_t>(np) * ps.ly, 0.0f);
        ps.ez.assign(static_cast<size_t>(np) * ps.lz, 0.0f);
        ps.pz0.assign(static_cast<size_t>(np), 0);
        ps.pz1.assign(static_cast<size_t>(np), 0);

        for (int ip = 0; ip < np; ++ip) {
            const int gp = p0 + ip;
            const float alpha = prim_alpha[gp];
            const float cl = prim_cl[gp];
            const int* pb = prim_bbox + 6 * gp;
            const int px0 = std::max(gx0, pb[0]) - gx0;
            const int px1 = std::min(gx1, pb[1]) - gx0;
            const int py0 = std::max(gy0, pb[2]) - gy0;
            const int py1 = std::min(gy1, pb[3]) - gy0;
            const int kz0 = std::max(gz0, pb[4]) - gz0;
            const int kz1 = std::min(gz1, pb[5]) - gz0;
            ps.pz0[ip] = kz0;
            ps.pz1[ip] = kz1;
            if (px0 >= px1 || py0 >= py1 || kz0 >= kz1) continue;

            float* ex = ps.ex.data() + static_cast<size_t>(ip) * ps.lx;
            float* ey = ps.ey.data() + static_cast<size_t>(ip) * ps.ly;
            float* ez = ps.ez.data() + static_cast<size_t>(ip) * ps.lz;
            for (int i = px0; i < px1; ++i) {
                const float e = -alpha * ps.dx[i] * ps.dx[i];
                ex[i] = (e > -40.0f) ? (cl * std::exp(e)) : 0.0f;
            }
            for (int j = py0; j < py1; ++j) {
                const float e = -alpha * ps.dy[j] * ps.dy[j];
                ey[j] = (e > -40.0f) ? std::exp(e) : 0.0f;
            }
            for (int k = kz0; k < kz1; ++k) {
                const float e = -alpha * ps.dz[k] * ps.dz[k];
                ez[k] = (e > -40.0f) ? std::exp(e) : 0.0f;
            }
        }
        shells.push_back(std::move(ps));
    }

    if (shells.empty()) {
        std::memset(out_values, 0, static_cast<size_t>(n_mos) * total * sizeof(float));
        return 0;
    }

    // Step 2: Bucket active shells into 16x16 XY column tiles in strictly increasing shell order (Invariant #1)
    constexpr int kTile = 16;
    const int ntx = (nx + kTile - 1) / kTile;
    const int nty = (ny + kTile - 1) / kTile;
    const int n_tiles = ntx * nty;
    std::vector<std::vector<int>> tile_shells(static_cast<size_t>(n_tiles));
    const int n_act = static_cast<int>(shells.size());
    for (int s = 0; s < n_act; ++s) {
        const PrecompShell& ps = shells[s];
        const int tx0 = ps.gx0 / kTile;
        const int tx1 = (ps.gx1 - 1) / kTile;
        const int ty0 = ps.gy0 / kTile;
        const int ty1 = (ps.gy1 - 1) / kTile;
        for (int tx = tx0; tx <= tx1; ++tx) {
            for (int ty = ty0; ty <= ty1; ++ty) {
                tile_shells[static_cast<size_t>(tx * nty + ty)].push_back(s);
            }
        }
    }

    // Step 3: Dynamic atomic tile stealing across worker threads
    std::atomic<int> next_tile{0};
    auto eval_worker = [&]() {
        std::vector<float> rad_row(static_cast<size_t>(nz), 0.0f);
        while (true) {
            const int tid = next_tile.fetch_add(1, std::memory_order_relaxed);
            if (tid >= n_tiles) break;
            const int tx = tid / nty;
            const int ty = tid % nty;
            const int tx0 = tx * kTile;
            const int tx1 = std::min(nx, tx0 + kTile);
            const int ty0 = ty * kTile;
            const int ty1 = std::min(ny, ty0 + kTile);

            // Zero-initialize this tile's disjoint output columns for all n_mos
            for (int m = 0; m < n_mos; ++m) {
                float* mo_base = out_values + static_cast<size_t>(m) * total;
                for (int ix = tx0; ix < tx1; ++ix) {
                    float* col = mo_base + static_cast<size_t>(ix) * sx + static_cast<size_t>(ty0) * sy;
                    std::memset(col, 0, static_cast<size_t>(ty1 - ty0) * sy * sizeof(float));
                }
            }

            const std::vector<int>& sh_list = tile_shells[static_cast<size_t>(tid)];
            if (sh_list.empty()) continue;

            for (int s_idx : sh_list) {
                const PrecompShell& ps = shells[static_cast<size_t>(s_idx)];
                const int ix0 = std::max(tx0, ps.gx0);
                const int ix1 = std::min(tx1, ps.gx1);
                const int iy0 = std::max(ty0, ps.gy0);
                const int iy1 = std::min(ty1, ps.gy1);
                if (ix0 >= ix1 || iy0 >= iy1) continue;

                const int lx = ps.lx;
                const int ly = ps.ly;
                const int lz = ps.lz;
                const int np = ps.np;
                const float* dz_ptr = ps.dz.data();

                for (int ix = ix0; ix < ix1; ++ix) {
                    const int li = ix - ps.gx0;
                    const float x = ps.dx[li];
                    const float x2 = x * x;
                    const size_t x_off = static_cast<size_t>(ix) * sx;

                    for (int iy = iy0; iy < iy1; ++iy) {
                        const int lj = iy - ps.gy0;
                        int k_lo = lz;
                        int k_hi = 0;
                        bool cleared = false;

                        for (int ip = 0; ip < np; ++ip) {
                            const float cxy = ps.ex[static_cast<size_t>(ip) * lx + li] *
                                              ps.ey[static_cast<size_t>(ip) * ly + lj];
                            if (cxy == 0.0f) continue;
                            const int kz0 = ps.pz0[ip];
                            const int kz1 = ps.pz1[ip];
                            if (kz0 >= kz1) continue;
                            if (!cleared) {
                                std::memset(rad_row.data(), 0, static_cast<size_t>(lz) * sizeof(float));
                                cleared = true;
                            }
                            if (kz0 < k_lo) k_lo = kz0;
                            if (kz1 > k_hi) k_hi = kz1;
                            const float* ez = ps.ez.data() + static_cast<size_t>(ip) * lz;
                            for (int k = kz0; k < kz1; ++k) {
                                rad_row[k] += cxy * ez[k];
                            }
                        }
                        if (!cleared || k_lo >= k_hi) continue;

                        const float y = ps.dy[lj];
                        const float y2 = y * y;
                        const size_t col_off = x_off + static_cast<size_t>(iy) * sy + static_cast<size_t>(ps.gz0);

                        if (ps.l == 0) {
                            for (int m = 0; m < n_mos; ++m) {
                                const float a0 = ps.poly[stride * m];
                                if (a0 == 0.0f) continue;
                                float* dst = out_values + static_cast<size_t>(m) * total + col_off;
                                for (int k = k_lo; k < k_hi; ++k) {
                                    dst[k] += rad_row[k] * a0;
                                }
                            }
                        } else if (ps.l == 1) {
                            for (int m = 0; m < n_mos; ++m) {
                                const float* P = ps.poly + stride * m;
                                const float a0 = P[0] * x + P[1] * y;
                                const float a1 = P[2];
                                if (a0 == 0.0f && a1 == 0.0f) continue;
                                float* dst = out_values + static_cast<size_t>(m) * total + col_off;
                                for (int k = k_lo; k < k_hi; ++k) {
                                    dst[k] += rad_row[k] * (a0 + a1 * dz_ptr[k]);
                                }
                            }
                        } else if (ps.l == 2) {
                            const float xy = x * y;
                            for (int m = 0; m < n_mos; ++m) {
                                const float* P = ps.poly + stride * m;
                                const float a0 = P[0] * x2 + P[1] * y2 + P[3] * xy;
                                const float a1 = P[4] * x + P[5] * y;
                                const float a2 = P[2];
                                float* dst = out_values + static_cast<size_t>(m) * total + col_off;
                                for (int k = k_lo; k < k_hi; ++k) {
                                    const float z = dz_ptr[k];
                                    dst[k] += rad_row[k] * (a0 + z * (a1 + z * a2));
                                }
                            }
                        } else if (ps.l == 3) {
                            const float x3 = x2 * x;
                            const float y3 = y2 * y;
                            const float x2y = x2 * y;
                            const float xy2 = x * y2;
                            const float xy = x * y;
                            for (int m = 0; m < n_mos; ++m) {
                                const float* P = ps.poly + stride * m;
                                const float a0 = P[0] * x3 + P[1] * y3 + P[3] * x2y + P[5] * xy2;
                                const float a1 = P[4] * x2 + P[6] * y2 + P[9] * xy;
                                const float a2 = P[7] * x + P[8] * y;
                                const float a3 = P[2];
                                float* dst = out_values + static_cast<size_t>(m) * total + col_off;
                                for (int k = k_lo; k < k_hi; ++k) {
                                    const float z = dz_ptr[k];
                                    dst[k] += rad_row[k] * (a0 + z * (a1 + z * (a2 + z * a3)));
                                }
                            }
                        } else if (ps.l == 4) {
                            for (int m = 0; m < n_mos; ++m) {
                                const float* P = ps.poly + stride * m;
                                const float a0 = P[0]*x2*x2 + P[1]*y2*y2 + P[3]*x2*x*y
                                               + P[5]*y2*y*x + P[9]*x2*y2;
                                const float a1 = P[4]*x2*x + P[6]*y2*y + P[12]*x2*y + P[13]*y2*x;
                                const float a2 = P[10]*x2 + P[11]*y2 + P[14]*x*y;
                                const float a3 = P[7]*x + P[8]*y;
                                float* dst = out_values + static_cast<size_t>(m) * total + col_off;
                                for (int k = k_lo; k < k_hi; ++k) {
                                    const float z = dz_ptr[k];
                                    dst[k] += rad_row[k]*(a0 + z*(a1 + z*(a2 + z*(a3 + z*P[2]))));
                                }
                            }
                        }
                    }
                }
            }
        }
    };

    const unsigned hw = std::max(1u, std::min(16u, std::thread::hardware_concurrency()));
    int workers = (n_threads > 0) ? std::min(n_threads, static_cast<int>(hw)) : static_cast<int>(hw);
    workers = std::max(1, std::min(workers, n_tiles));
    if (workers <= 1 || total < 32768) {
        eval_worker();
    } else {
        std::vector<std::thread> threads;
        threads.reserve(static_cast<size_t>(workers));
        for (int t = 0; t < workers; ++t) {
            threads.emplace_back(eval_worker);
        }
        for (auto& th : threads) th.join();
    }
    return 0;
}

} // namespace

OV_ISO_EXPORT int ov_eval_mo_grid(
    int nx, int ny, int nz,
    const double* ax_x,
    const double* ax_y,
    const double* ax_z,
    int n_shells,
    const int32_t* sh_l,
    const double* sh_center,
    const int32_t* sh_bbox,
    const int32_t* sh_prim_off,
    const float* sh_poly,
    const float* prim_alpha,
    const float* prim_cl,
    const int32_t* prim_bbox,
    int n_threads,
    float* out_values
) {
    return eval_mo_grid_core(
        nx, ny, nz, ax_x, ax_y, ax_z, n_shells, /*n_mos=*/1,
        sh_l, sh_center, sh_bbox, sh_prim_off, sh_poly,
        prim_alpha, prim_cl, prim_bbox, n_threads, out_values
    );
}

OV_ISO_EXPORT int ov_eval_mo_grid_batch(
    int nx, int ny, int nz,
    const double* ax_x,
    const double* ax_y,
    const double* ax_z,
    int n_shells,
    int n_mos,
    const int32_t* sh_l,
    const double* sh_center,
    const int32_t* sh_bbox,
    const int32_t* sh_prim_off,
    const float* sh_poly,
    const float* prim_alpha,
    const float* prim_cl,
    const int32_t* prim_bbox,
    int n_threads,
    float* out_values
) {
    return eval_mo_grid_core(
        nx, ny, nz, ax_x, ax_y, ax_z, n_shells, n_mos,
        sh_l, sh_center, sh_bbox, sh_prim_off, sh_poly,
        prim_alpha, prim_cl, prim_bbox, n_threads, out_values
    );
}

// Multi-threaded analytical GTO wave-function gradient \nabla_{Bohr} \psi(r) at arbitrary 3D points.
OV_ISO_EXPORT int ov_eval_mo_grad_points(
    int n_pts,
    const double* pts_bohr,
    int n_shells,
    const int32_t* sh_l,
    const double* sh_center,
    const double* sh_rcut2,
    const int32_t* sh_prim_off,
    const double* sh_poly,
    const double* prim_alpha,
    const double* prim_cl,
    int n_threads,
    double* out_grad_bohr
) {
    if (n_pts < 0 || !out_grad_bohr || (n_pts > 0 && !pts_bohr)) {
        return -1;
    }
    if (n_pts == 0) {
        return 0;
    }
    if (n_shells <= 0) {
        std::memset(out_grad_bohr, 0, static_cast<size_t>(n_pts) * 3 * sizeof(double));
        return 0;
    }

    const int stride = std::find(sh_l, sh_l + n_shells, 4) == sh_l + n_shells ? 10 : 15;
    constexpr int kChunk = 256;
    const int n_chunks = (n_pts + kChunk - 1) / kChunk;
    std::atomic<int> next_chunk{0};

    auto worker = [&]() {
        while (true) {
            const int cid = next_chunk.fetch_add(1, std::memory_order_relaxed);
            if (cid >= n_chunks) break;
            const int i0 = cid * kChunk;
            const int i1 = std::min(n_pts, i0 + kChunk);

            for (int i = i0; i < i1; ++i) {
                const double px = pts_bohr[3 * i];
                const double py = pts_bohr[3 * i + 1];
                const double pz = pts_bohr[3 * i + 2];
                double gx = 0.0, gy = 0.0, gz = 0.0;

                for (int s = 0; s < n_shells; ++s) {
                    const double dx = px - sh_center[3 * s];
                    const double dy = py - sh_center[3 * s + 1];
                    const double dz = pz - sh_center[3 * s + 2];
                    const double r2 = dx * dx + dy * dy + dz * dz;
                    const double rcut2 = sh_rcut2[s];
                    if (rcut2 > 0.0 && r2 > rcut2) continue;

                    const int p0 = sh_prim_off[s];
                    const int p1 = sh_prim_off[s + 1];
                    double radial = 0.0;
                    double radial_dr2 = 0.0;
                    for (int gp = p0; gp < p1; ++gp) {
                        const double a = prim_alpha[gp];
                        const double ar2 = a * r2;
                        if (ar2 > 42.0) continue;
                        const double ev = prim_cl[gp] * std::exp(-ar2);
                        radial += ev;
                        radial_dr2 -= a * ev;
                    }
                    if (radial == 0.0 && radial_dr2 == 0.0) continue;

                    const int l_val = sh_l[s];
                    const double* P = sh_poly + stride * s;
                    if (l_val == 0) {
                        const double scale = 2.0 * P[0] * radial_dr2;
                        gx += scale * dx;
                        gy += scale * dy;
                        gz += scale * dz;
                    } else if (l_val == 1) {
                        const double A = P[0] * dx + P[1] * dy + P[2] * dz;
                        const double two_dr = 2.0 * radial_dr2 * A;
                        gx += radial * P[0] + two_dr * dx;
                        gy += radial * P[1] + two_dr * dy;
                        gz += radial * P[2] + two_dr * dz;
                    } else if (l_val == 2) {
                        const double x2 = dx * dx, y2 = dy * dy, z2 = dz * dz;
                        const double A = P[0] * x2 + P[1] * y2 + P[2] * z2
                                       + P[3] * dx * dy + P[4] * dx * dz + P[5] * dy * dz;
                        const double Ax = 2.0 * P[0] * dx + P[3] * dy + P[4] * dz;
                        const double Ay = 2.0 * P[1] * dy + P[3] * dx + P[5] * dz;
                        const double Az = 2.0 * P[2] * dz + P[4] * dx + P[5] * dy;
                        const double two_dr = 2.0 * radial_dr2 * A;
                        gx += radial * Ax + two_dr * dx;
                        gy += radial * Ay + two_dr * dy;
                        gz += radial * Az + two_dr * dz;
                    } else if (l_val == 3) {
                        const double x2 = dx * dx, y2 = dy * dy, z2 = dz * dz;
                        const double xy = dx * dy, xz = dx * dz, yz = dy * dz;
                        const double A = P[0] * x2 * dx + P[1] * y2 * dy + P[2] * z2 * dz
                                       + P[3] * x2 * dy + P[4] * x2 * dz + P[5] * dx * y2
                                       + P[6] * y2 * dz + P[7] * dx * z2 + P[8] * dy * z2
                                       + P[9] * xy * dz;
                        const double Ax = 3.0 * P[0] * x2 + 2.0 * P[3] * xy + 2.0 * P[4] * xz
                                        + P[5] * y2 + P[7] * z2 + P[9] * yz;
                        const double Ay = 3.0 * P[1] * y2 + P[3] * x2 + 2.0 * P[5] * xy
                                        + 2.0 * P[6] * yz + P[8] * z2 + P[9] * xz;
                        const double Az = 3.0 * P[2] * z2 + P[4] * x2 + P[6] * y2
                                        + 2.0 * P[7] * xz + 2.0 * P[8] * yz + P[9] * xy;
                        const double two_dr = 2.0 * radial_dr2 * A;
                        gx += radial * Ax + two_dr * dx;
                        gy += radial * Ay + two_dr * dy;
                        gz += radial * Az + two_dr * dz;
                    } else if (l_val == 4) {
                        // Quartic monomial order matches the Molden 15G Cartesian ordering.
                        static constexpr int powers[][3] = {{4,0,0},{0,4,0},{0,0,4},
                            {3,1,0},{3,0,1},{1,3,0},{0,3,1},{1,0,3},{0,1,3},
                            {2,2,0},{2,0,2},{0,2,2},{2,1,1},{1,2,1},{1,1,2}};
                        const double xp[] = {1., dx, dx*dx, dx*dx*dx, dx*dx*dx*dx};
                        const double yp[] = {1., dy, dy*dy, dy*dy*dy, dy*dy*dy*dy};
                        const double zp[] = {1., dz, dz*dz, dz*dz*dz, dz*dz*dz*dz};
                        double A = 0., Ax = 0., Ay = 0., Az = 0.;
                        for (int k = 0; k < 15; ++k) {
                            const auto& [u,v,w] = powers[k];
                            A += P[k]*xp[u]*yp[v]*zp[w];
                            if (u) Ax += u*P[k]*xp[u-1]*yp[v]*zp[w];
                            if (v) Ay += v*P[k]*xp[u]*yp[v-1]*zp[w];
                            if (w) Az += w*P[k]*xp[u]*yp[v]*zp[w-1];
                        }
                        gx += radial*Ax + 2.*radial_dr2*A*dx;
                        gy += radial*Ay + 2.*radial_dr2*A*dy;
                        gz += radial*Az + 2.*radial_dr2*A*dz;
                    }
                }

                out_grad_bohr[3 * i]     = gx;
                out_grad_bohr[3 * i + 1] = gy;
                out_grad_bohr[3 * i + 2] = gz;
            }
        }
    };

    const unsigned hw = std::max(1u, std::min(16u, std::thread::hardware_concurrency()));
    int workers = (n_threads > 0) ? std::min(n_threads, static_cast<int>(hw)) : static_cast<int>(hw);
    workers = std::max(1, std::min(workers, n_chunks));
    if (workers <= 1 || n_pts < 512) {
        worker();
    } else {
        std::vector<std::thread> threads;
        threads.reserve(static_cast<size_t>(workers));
        for (int t = 0; t < workers; ++t) threads.emplace_back(worker);
        for (auto& th : threads) th.join();
    }
    return 0;
}

namespace {

// Exact 1D Felzenszwalb-Huttenlocher parabolic lower envelope:
// out[p] = min(cap2, min_q ((p - q)^2 + f[q]))
inline void edt_parabola_1d(
    const float* f,
    float* out,
    int n,
    float cap2,
    int* v,
    double* z
) noexcept {
    int k = 0;
    v[0] = 0;
    z[0] = -1e30;
    z[1] = 1e30;
    for (int q = 1; q < n; ++q) {
        const double fq = static_cast<double>(f[q]) + static_cast<double>(q) * q;
        double s = 0.0;
        while (true) {
            const int r = v[k];
            const double fr = static_cast<double>(f[r]) + static_cast<double>(r) * r;
            s = (fq - fr) / static_cast<double>(2 * (q - r));
            if (k <= 0 || s > z[k]) break;
            --k;
        }
        ++k;
        v[k] = q;
        z[k] = s;
        z[k + 1] = 1e30;
    }
    k = 0;
    for (int p = 0; p < n; ++p) {
        const double pd = static_cast<double>(p);
        while (z[k + 1] < pd) {
            ++k;
        }
        const float dp = static_cast<float>(p - v[k]);
        const float val = dp * dp + f[v[k]];
        out[p] = (val < cap2) ? val : cap2;
    }
}

} // namespace

// Exact O(N) 3-pass separable Euclidean Distance Transform for SES probe erosion (Invariant #2).
OV_ISO_EXPORT int ov_erode_envelope_edt(
    const float* field,
    int nx, int ny, int nz,
    float radius,
    float step,
    int n_threads,
    float* out_eroded
) {
    if (!field || !out_eroded || nx <= 0 || ny <= 0 || nz <= 0 || step <= 0.0f) {
        return -1;
    }
    const int reach = std::max(1, static_cast<int>(std::ceil(radius / step)) + 3);
    const float cap = static_cast<float>(reach + 1);
    const float cap2 = cap * cap;
    const float thresh = -0.5f * step;
    const size_t sy = static_cast<size_t>(nz);
    const size_t sx = static_cast<size_t>(ny) * sy;

    const unsigned hw = std::max(1u, std::min(16u, std::thread::hardware_concurrency()));
    int workers = (n_threads > 0) ? std::min(n_threads, static_cast<int>(hw)) : static_cast<int>(hw);
    const size_t total = static_cast<size_t>(nx) * sx;

    // Pass 1 (along X): exact two-sweep 1D squared distance to {field > -0.5 * step}
    std::atomic<int> next_y{0};
    auto pass1_worker = [&]() {
        std::vector<float> dist_z(static_cast<size_t>(nz));
        while (true) {
            const int y = next_y.fetch_add(1, std::memory_order_relaxed);
            if (y >= ny) break;
            std::fill(dist_z.begin(), dist_z.end(), cap);
            for (int x = 0; x < nx; ++x) {
                const size_t off = static_cast<size_t>(x) * sx + static_cast<size_t>(y) * sy;
                const float* src = field + off;
                float* dst = out_eroded + off;
                for (int z = 0; z < nz; ++z) {
                    const float d = (src[z] > thresh) ? 0.0f : std::min(cap, dist_z[z] + 1.0f);
                    dist_z[z] = d;
                    dst[z] = d;
                }
            }
            std::fill(dist_z.begin(), dist_z.end(), cap);
            for (int x = nx - 1; x >= 0; --x) {
                const size_t off = static_cast<size_t>(x) * sx + static_cast<size_t>(y) * sy;
                const float* src = field + off;
                float* dst = out_eroded + off;
                for (int z = 0; z < nz; ++z) {
                    const float b = (src[z] > thresh) ? 0.0f : std::min(cap, dist_z[z] + 1.0f);
                    dist_z[z] = b;
                    const float d = std::min(dst[z], b);
                    dst[z] = d * d;
                }
            }
        }
    };

    const int w1 = std::max(1, std::min(workers, ny));
    if (w1 <= 1 || total < 65536) {
        pass1_worker();
    } else {
        std::vector<std::thread> threads;
        threads.reserve(static_cast<size_t>(w1));
        for (int t = 0; t < w1; ++t) threads.emplace_back(pass1_worker);
        for (auto& th : threads) th.join();
    }

    // Pass 2 (along Y) & Pass 3 (along Z) + final continuous SDF conversion per X-plane
    std::atomic<int> next_x{0};
    auto pass23_worker = [&]() {
        const int max_dim = std::max(ny, nz);
        std::vector<float> f_buf(static_cast<size_t>(max_dim));
        std::vector<float> g_buf(static_cast<size_t>(max_dim));
        std::vector<int> v_buf(static_cast<size_t>(max_dim) + 1);
        std::vector<double> z_buf(static_cast<size_t>(max_dim) + 2);

        while (true) {
            const int x = next_x.fetch_add(1, std::memory_order_relaxed);
            if (x >= nx) break;
            float* plane = out_eroded + static_cast<size_t>(x) * sx;

            // Pass 2 along Y
            for (int z = 0; z < nz; ++z) {
                bool any_lt = false;
                for (int y = 0; y < ny; ++y) {
                    const float val = plane[static_cast<size_t>(y) * sy + z];
                    f_buf[y] = val;
                    if (val < cap2) any_lt = true;
                }
                if (!any_lt) continue;
                edt_parabola_1d(f_buf.data(), g_buf.data(), ny, cap2, v_buf.data(), z_buf.data());
                for (int y = 0; y < ny; ++y) {
                    plane[static_cast<size_t>(y) * sy + z] = g_buf[y];
                }
            }

            // Pass 3 along Z + continuous narrow-band signed distance: radius - step * sqrt(d2)
            const float cap_val = radius - step * cap;
            for (int y = 0; y < ny; ++y) {
                float* row = plane + static_cast<size_t>(y) * sy;
                bool any_lt = false;
                for (int z = 0; z < nz; ++z) {
                    if (row[z] < cap2) {
                        any_lt = true;
                        break;
                    }
                }
                if (!any_lt) {
                    std::fill(row, row + nz, cap_val);
                    continue;
                }
                edt_parabola_1d(row, g_buf.data(), nz, cap2, v_buf.data(), z_buf.data());
                for (int z = 0; z < nz; ++z) {
                    row[z] = radius - step * std::sqrt(g_buf[z]);
                }
            }
        }
    };

    const int w2 = std::max(1, std::min(workers, nx));
    if (w2 <= 1 || total < 65536) {
        pass23_worker();
    } else {
        std::vector<std::thread> threads;
        threads.reserve(static_cast<size_t>(w2));
        for (int t = 0; t < w2; ++t) threads.emplace_back(pass23_worker);
        for (auto& th : threads) th.join();
    }
    return 0;
}

// O(N) 3D cell-list multi-threaded solid-angle ambient exposure for publication ball-and-stick presets.
OV_ISO_EXPORT int ov_ambient_exposure(
    int n_dirs,
    const double* dirs,
    int n_atoms,
    const double* centers,
    const double* radii,
    float* out_weights
) {
    if (n_dirs <= 0 || n_atoms < 0 || !dirs || !out_weights || (n_atoms > 0 && (!centers || !radii))) {
        return -1;
    }
    const size_t total = static_cast<size_t>(n_atoms) * static_cast<size_t>(n_dirs);
    if (n_atoms == 0) {
        return 0;
    }
    if (n_atoms == 1) {
        std::fill(out_weights, out_weights + total, 1.0f);
        return 0;
    }

    double min_x = centers[0], min_y = centers[1], min_z = centers[2];
    double max_x = min_x, max_y = min_y, max_z = min_z;
    double r_max = radii[0];
    for (int i = 1; i < n_atoms; ++i) {
        const double x = centers[3 * i], y = centers[3 * i + 1], z = centers[3 * i + 2];
        if (x < min_x) min_x = x;
        if (x > max_x) max_x = x;
        if (y < min_y) min_y = y;
        if (y > max_y) max_y = y;
        if (z < min_z) min_z = z;
        if (z > max_z) max_z = z;
        if (radii[i] > r_max) r_max = radii[i];
    }

    const double max_span = std::max({max_x - min_x, max_y - min_y, max_z - min_z});
    const double cell_h = std::max({1.0, 2.0 * r_max + 1.8001, max_span / 96.0});
    const double inv_h = 1.0 / cell_h;
    const int gx = std::max(1, std::min(128, static_cast<int>(std::floor((max_x - min_x) * inv_h)) + 1));
    const int gy = std::max(1, std::min(128, static_cast<int>(std::floor((max_y - min_y) * inv_h)) + 1));
    const int gz = std::max(1, std::min(128, static_cast<int>(std::floor((max_z - min_z) * inv_h)) + 1));
    const int n_cells = gx * gy * gz;

    std::vector<int> head(static_cast<size_t>(n_cells), -1);
    std::vector<int> next(static_cast<size_t>(n_atoms), -1);
    auto cell_coord = [](double v, double lo, double ih, int gmax) -> int {
        int c = static_cast<int>(std::floor((v - lo) * ih));
        if (c < 0) c = 0;
        if (c >= gmax) c = gmax - 1;
        return c;
    };
    for (int i = 0; i < n_atoms; ++i) {
        const int cx = cell_coord(centers[3 * i],     min_x, inv_h, gx);
        const int cy = cell_coord(centers[3 * i + 1], min_y, inv_h, gy);
        const int cz = cell_coord(centers[3 * i + 2], min_z, inv_h, gz);
        const int cid = (cx * gy + cy) * gz + cz;
        next[i] = head[cid];
        head[cid] = i;
    }

    std::atomic<int> next_atom{0};
    constexpr int kAtomChunk = 32;
    auto worker = [&]() {
        std::vector<int> nbrs;
        nbrs.reserve(64);
        while (true) {
            const int i0 = next_atom.fetch_add(kAtomChunk, std::memory_order_relaxed);
            if (i0 >= n_atoms) break;
            const int i1 = std::min(n_atoms, i0 + kAtomChunk);

            for (int i = i0; i < i1; ++i) {
                const double cx_i = centers[3 * i];
                const double cy_i = centers[3 * i + 1];
                const double cz_i = centers[3 * i + 2];
                const double r_i = radii[i];

                const int bx = cell_coord(cx_i, min_x, inv_h, gx);
                const int by = cell_coord(cy_i, min_y, inv_h, gy);
                const int bz = cell_coord(cz_i, min_z, inv_h, gz);

                nbrs.clear();
                for (int dx = std::max(0, bx - 1); dx <= std::min(gx - 1, bx + 1); ++dx) {
                    for (int dy = std::max(0, by - 1); dy <= std::min(gy - 1, by + 1); ++dy) {
                        for (int dz = std::max(0, bz - 1); dz <= std::min(gz - 1, bz + 1); ++dz) {
                            int j = head[(dx * gy + dy) * gz + dz];
                            while (j != -1) {
                                if (j != i) {
                                    const double ox = centers[3 * j] - cx_i;
                                    const double oy = centers[3 * j + 1] - cy_i;
                                    const double oz = centers[3 * j + 2] - cz_i;
                                    const double d2 = ox * ox + oy * oy + oz * oz;
                                    const double cut = r_i + radii[j] + 1.8;
                                    if (d2 > 1e-12 && d2 < cut * cut) {
                                        nbrs.push_back(j);
                                    }
                                }
                                j = next[j];
                            }
                        }
                    }
                }

                float* dst = out_weights + static_cast<size_t>(i) * n_dirs;
                if (nbrs.empty()) {
                    std::fill(dst, dst + n_dirs, 1.0f);
                    continue;
                }

                for (int d = 0; d < n_dirs; ++d) {
                    const double ux = dirs[3 * d];
                    const double uy = dirs[3 * d + 1];
                    const double uz = dirs[3 * d + 2];
                    const double px = cx_i + ux * r_i;
                    const double py = cy_i + uy * r_i;
                    const double pz = cz_i + uz * r_i;
                    double shade = 0.0;
                    for (int j : nbrs) {
                        const double ox = centers[3 * j]     - px;
                        const double oy = centers[3 * j + 1] - py;
                        const double oz = centers[3 * j + 2] - pz;
                        const double len = std::max(std::sqrt(ox * ox + oy * oy + oz * oz), 1e-5);
                        const double proj = (ux * ox + uy * oy + uz * oz) / len;
                        if (proj > 0.0) {
                            const double rj = radii[j];
                            const double ratio2 = std::min(1.0, (rj * rj) / (len * len));
                            const double solid_angle = 1.0 - std::sqrt(1.0 - ratio2);
                            shade += proj * solid_angle;
                        }
                    }
                    if (shade > 0.58) shade = 0.58;
                    dst[d] = static_cast<float>(1.0 - 0.54 * shade);
                }
            }
        }
    };

    const unsigned hw = std::max(1u, std::min(8u, std::thread::hardware_concurrency()));
    if (n_atoms < 128 || hw <= 1) {
        worker();
    } else {
        const int nw = std::min((n_atoms + kAtomChunk - 1) / kAtomChunk, static_cast<int>(hw));
        std::vector<std::thread> threads;
        threads.reserve(static_cast<size_t>(nw));
        for (int t = 0; t < nw; ++t) threads.emplace_back(worker);
        for (auto& th : threads) th.join();
    }
    return 0;
}
