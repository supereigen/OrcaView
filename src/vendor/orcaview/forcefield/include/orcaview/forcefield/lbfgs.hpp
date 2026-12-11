// ORCA View v2 — 力场优化器
// lbfgs.hpp —— 有限内存 BFGS（两循环递归 + Armijo 回溯线搜索）
//
// 纯 C++20、无依赖。目标函数 fg(x) 返回能量与梯度（都是扁平 double 数组）。
// 用固定原子时，由 optimizer.hpp 把「自由度」压缩成只含可动原子的 x，天然免疫固定原子被移动。
#pragma once

#include <cmath>
#include <deque>
#include <functional>
#include <vector>

namespace ov::ff {

class Lbfgs {
public:
    struct Options {
        int max_iterations = 800;
        int memory = 8;            // L-BFGS 记忆步数
        double gtol = 1e-4;        // 收敛判据：max|g| < gtol（kcal/mol/Å）
        double ftol = 1e-4;        // Armijo 充分下降系数
        double step_min = 1e-12;
        double max_step = 0.5;     // 单步最大位移（Å），防过刚键项一步跨太远
        int max_line_search = 40;
    };

    struct Result {
        int iterations = 0;
        int n_fev = 0;
        double energy = 0.0;
        double rms_grad = 0.0;
        double max_grad = 0.0;
        bool converged = false;
    };

    // fg(x) -> 写能量到 *e、梯度到 *g（x 与 g 长度相等）。原地优化 x。
    Result minimize(std::function<void(const double*, double*, double*)> fg,
                    std::vector<double>& x, const Options& opt = {}) const {
        const int n = static_cast<int>(x.size());
        Result res;
        std::vector<double> g(n), xnew(n), gnew(n), p(n), q(n), r(n);
        std::vector<double> gscratch(n);

        double e = 0.0;
        fg(x.data(), &e, g.data());
        ++res.n_fev;

        std::deque<std::vector<double>> S, Y;
        std::deque<double> rho;
        double gamma = 1.0;   // H0 缩放（首步退化为最速下降）

        for (int it = 0; it < opt.max_iterations; ++it) {
            double gmax = 0.0, gsum = 0.0;
            for (int i = 0; i < n; ++i) { const double a = std::fabs(g[i]); if (a > gmax) gmax = a; gsum += g[i] * g[i]; }
            res.rms_grad = std::sqrt(gsum / n);
            res.max_grad = gmax;
            if (gmax < opt.gtol) { res.converged = true; break; }

            // ---- 两循环递归求方向 p = -H g ----
            q = g;
            std::vector<double> alpha(S.size());
            for (int k = static_cast<int>(S.size()) - 1; k >= 0; --k) {
                alpha[k] = rho[k] * dot(S[k], q);
                for (int i = 0; i < n; ++i) q[i] -= alpha[k] * Y[k][i];
            }
            for (int i = 0; i < n; ++i) r[i] = gamma * q[i];
            for (int k = 0; k < static_cast<int>(S.size()); ++k) {
                const double beta = rho[k] * dot(Y[k], r);
                for (int i = 0; i < n; ++i) r[i] += S[k][i] * (alpha[k] - beta);
            }
            for (int i = 0; i < n; ++i) p[i] = -r[i];

            // 首步长：限制单步最大位移
            double pmax = 0.0;
            for (int i = 0; i < n; ++i) pmax = std::max(pmax, std::fabs(p[i]));
            double alpha_step = 1.0;
            if (pmax > 1e-12) alpha_step = std::min(1.0, opt.max_step / pmax);

            // ---- Armijo 回溯线搜索 ----
            const double gtp = dot(g, p);
            if (gtp >= 0.0) { // 方向不是下降方向（数值异常），回退最速下降
                for (int i = 0; i < n; ++i) p[i] = -g[i];
            }
            const double gtp2 = dot(g, p);
            double enew = 0.0;
            bool accepted = false;
            for (int ls = 0; ls < opt.max_line_search; ++ls) {
                for (int i = 0; i < n; ++i) xnew[i] = x[i] + alpha_step * p[i];
                fg(xnew.data(), &enew, gscratch.data());
                ++res.n_fev;
                if (enew <= e + opt.ftol * alpha_step * gtp2) { accepted = true; break; }
                alpha_step *= 0.5;
                if (alpha_step < opt.step_min) break;
            }
            if (!accepted) {
                // 线搜索失败：仍接受无改善的一小步（或直接停），保守起见停
                break;
            }

            // ---- 更新历史 ----
            for (int i = 0; i < n; ++i) gnew[i] = gscratch[i];
            std::vector<double> s(n), y(n);
            double ys = 0.0, yy = 0.0;
            for (int i = 0; i < n; ++i) {
                s[i] = alpha_step * p[i];
                y[i] = gnew[i] - g[i];
                ys += s[i] * y[i];
                yy += y[i] * y[i];
            }
            if (ys > 1e-12) {
                S.push_front(std::move(s));
                Y.push_front(std::move(y));
                rho.push_front(1.0 / ys);
                if (static_cast<int>(S.size()) > opt.memory) { S.pop_back(); Y.pop_back(); rho.pop_back(); }
                gamma = ys / (yy > 1e-12 ? yy : 1.0);
            }

            x.swap(xnew);
            g.swap(gnew);
            e = enew;
            res.iterations = it + 1;
        }

        res.energy = e;
        // 收尾重算一次梯度统计（若提前 break 未刷新）
        {
            double gmax = 0.0, gsum = 0.0;
            for (int i = 0; i < n; ++i) { const double a = std::fabs(g[i]); if (a > gmax) gmax = a; gsum += g[i] * g[i]; }
            res.rms_grad = std::sqrt(gsum / n);
            res.max_grad = gmax;
            if (gmax < opt.gtol) res.converged = true;
        }
        return res;
    }

private:
    static double dot(const std::vector<double>& a, const std::vector<double>& b) {
        double s = 0.0;
        const size_t n = a.size() < b.size() ? a.size() : b.size();
        for (size_t i = 0; i < n; ++i) s += a[i] * b[i];
        return s;
    }
};

} // namespace ov::ff
