// Analytic Coulomb field of a contracted Gaussian density, in atomic units.
// Build the Hermite moments once. The same derivatives generate the electron
// density (Gaussian radial kernel) and the potential (Coulomb radial kernel).
#pragma once
#include <array>
#include <algorithm>
#include <atomic>
#include <vector>
#include <thread>
#include <cstdint>
#if defined(OV_USE_AVX2) && !defined(OV_SIMD_UNIT)
#define WIN32_LEAN_AND_MEAN
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#include <intrin.h>
#endif
#include <chrono>
#include <map>
#include <memory>
#include <tuple>
#include <stdexcept>

namespace ovfield {
using Check = int (*)();
using Tracked = int (*)(double);

// Only the caller of the synchronous API may enter Python. Pool workers
// account for completed units in an atomic counter, never claimed work.
struct Observer {
    Check cancel = nullptr;
    Tracked progress = nullptr;
    double base = 0., scale = 1.;
    Observer(Check fn) : cancel(fn) {}
    Observer(Tracked fn) : progress(fn) {}
    bool operator()(double fraction = 0.) const {
        return progress ? progress(base + scale*fraction) != 0 : cancel() != 0;
    }
    Observer interval(double lo, double hi) const {
        auto result = *this;
        result.base += scale*lo;
        result.scale *= hi-lo;
        return result;
    }
};
constexpr int L = 8;  // two g shells
constexpr double pi = 3.14159265358979323846;
constexpr int size(int l) { return (l+1)*(l+2)*(l+3)/6; }
constexpr int id(int i, int j, int k) {
    return size(i+j+k-1) + (i+j)*(i+j+1)/2 + i;
}
using Moments = std::array<double,size(L)>;
using Vec = std::array<double,3>;
struct Term { unsigned char i,j,k,n; double weight; };
struct Product {
    Vec c;
    double p, radius2;
    int order;
    size_t first, end;
    // Moments through quadrupole order, folded to avoid term-list work.
    double q[10];
    double trace=0;
};
// Each atom is a root. Descending distance shells admit progressively more
// translated Gaussian products. Translation is only used beyond the complete
// Gaussian far-tail cutoff of every child. The scalar path stays independent.
struct Cluster {
    Product moment{};
    double cutoff2 = 0.;
    std::vector<unsigned> members;
};
struct Root {
    Vec c;
    std::array<Cluster,6> shells;
};
struct Model {
    std::vector<Root> roots;
    std::vector<unsigned> direct;
    std::vector<double> amplitude;
    std::vector<Product> products;
    std::vector<Term> terms, density;
    std::vector<size_t> offsets{0};
    bool fast=false;
    double electrons = 0, skipped = 0;
};

#ifndef OV_SIMD_UNIT
#if defined(OV_USE_AVX2)
void field4(const Model&,const double*,int,int,const double*,double*,const std::atomic<bool>&);
void density4(double*,const double*,const double*,int,const double*,int);
inline bool simd() {
    int regs[4];
    __cpuid(regs,0);
    if (regs[0]<7) return false;
    __cpuidex(regs,1,0);
    constexpr int mask=(1<<12)|(1<<27)|(1<<28); // FMA, OSXSAVE, AVX
    if ((regs[2]&mask)!=mask || (_xgetbv(0)&6)!=6) return false;
    __cpuidex(regs,7,0);
    return (regs[1]&(1<<5))!=0;
}
#else
inline bool simd() {return false;}
#endif
inline double length2(const Vec& a) { return a[0]*a[0]+a[1]*a[1]+a[2]*a[2]; }
inline int choose_pairs(int i, int k) {
    int c=1;
    for (int s=0; s<k; ++s) c=c*(i-2*s)*(i-2*s-1)/(2*(s+1));
    return c;
}
// Each derivative acting on f(|r|^2) either contributes a coordinate or
// contracts with a previous coordinate. Group equal monomials before sampling.
inline void finish_product(Model& m, Vec c, double p, int l, const Moments& h) {
    Product b{c,p,(55.+2*l)/p,l,m.terms.size(),0,{}};
    double t[L+1][size(L)];
    for(int n=0;n<=l;++n) std::fill_n(t[n],size(n),0.);
    for (int i=0;i<=l;++i) for (int j=0;j<=l-i;++j) for(int k=0;k<=l-i-j;++k) {
        double a=h[id(i,j,k)];
        if (a==0.) continue;
        for(int x=0;x<=i/2;++x) for(int y=0;y<=j/2;++y) for(int z=0;z<=k/2;++z){
            int n=i+j+k-x-y-z;
            t[n][id(i-2*x,j-2*y,k-2*z)]+=a*choose_pairs(i,x)*choose_pairs(j,y)*choose_pairs(k,z);
        }
    }
    double radial_bound[L+1],tight_bound[L+1];
    radial_bound[0]=tight_bound[0]=1.;
    for(int d=1;d<=l;++d){
        radial_bound[d]=std::pow(d/(p*std::exp(1.)),d*.5);
        tight_bound[d]=std::pow(10*d/(p*std::exp(1.)),d*.5);
    }
    int degree=-1;
    double envelope=0, tight=0;
    const size_t old_density=m.density.size();
    double radial[L+1]={1.};
    for(int n=1;n<=l;++n) radial[n]=radial[n-1]*(-2*p);
    const double norm=std::pow(p/pi,1.5);
    for (int i=0;i<=l;++i) for (int j=0;j<=l-i;++j) for(int k=0;k<=l-i-j;++k) {
        int idx=id(i,j,k), d=i+j+k;
        double rho=0;
        for (int n=d; n<=(l+d)/2; ++n) {
            double a=t[n][idx];
            if(a==0.) continue;
            degree=std::max(n,degree);
            // Grid offsets are r-P, while derivatives act on P-r.
            rho+=(d%2?-a:a)*radial[n];
            if (n<=2 && n==d) b.q[idx]=a;
            else if(n==1 && d==0) b.trace=a;
            else m.terms.push_back({(unsigned char)i,(unsigned char)j,(unsigned char)k,(unsigned char)n,a});
        }
        // Bound |rho| by A exp(-p*r^2/2), including every polynomial term.
        if (rho!=0.) envelope+=std::abs(rho)*norm*radial_bound[d];
        // A second analytic envelope reserves 95% of the exponential for
        // spatial pruning; never increase the per-product error allowance.
        if (rho!=0.) tight+=std::abs(rho)*norm*tight_bound[d];
        if (rho!=0.) m.density.push_back({(unsigned char)i,(unsigned char)j,(unsigned char)k,0,rho*norm});
    }
    if (degree<0) return;
    // The integral and Coulomb potential of the envelope attain their
    // upper bounds at zero separation. Bound cumulative loss, not just pairs.
    double loss=envelope*std::max({1.,4*pi/p,std::pow(2*pi/p,1.5)});
    if(loss<1.e-13 && m.skipped+loss<1.e-10) {
        m.skipped+=loss;
        m.density.resize(old_density);
        m.terms.resize(b.first);
        return;
    }
    if(envelope>0.)
        b.radius2=std::min(b.radius2,std::max(0.,2*std::log(envelope/1.e-15)/p));
    if(tight>0.) b.radius2=std::min(b.radius2,std::max(0.,std::log(tight/1.e-15)/(.95*p)));
    b.order=degree;
    b.end=m.terms.size();
    m.offsets.push_back(m.density.size());
    m.electrons+=b.q[0];
    m.products.push_back(b);
    m.amplitude.push_back(tight);
    if(m.products.size()*sizeof(Product)+(m.density.size()+m.terms.size())*sizeof(Term)>850000000u)
        throw std::bad_alloc();
}

struct Axis {
    double e[5][5][L+1]{};
    Axis(int a,int b,double x,double y,double h) {
        e[0][0][0]=1.;
        for (int i=0;i<=a;++i) for (int j=0;j<=b;++j) {
            if (!i && !j) continue;
            auto& prev = i?e[i-1][j]:e[i][j-1];
            // The preceding Hermite polynomial has degree i+j-1.
            // Its next coefficient at k=i+j-1 is exactly zero, not stack data.
            for(int k=0;k<=i+j;++k)
                e[i][j][k]=(k<i+j?(i?x:y)*prev[k]:0.)+(k?h*prev[k-1]:0.)
                           +(k+1<i+j?(k+1)*prev[k+1]:0.);
        }
    }
};
struct Shell { int atom,l,off,num,prim,count; };
static_assert(sizeof(Shell)==6*sizeof(int));
using Powers=std::array<int,3>;

// Process one atom pair at a time. The same exponents in different
// contractions or angular channels have an identical product centre.

inline void classify(Model& m,const double *a,int atom) {
    const auto& b=m.products.back();
    const unsigned j=unsigned(m.products.size()-1);
    if(b.order>2) {m.direct.push_back(j);return;}
    const double x=b.c[0]-a[0], y=b.c[1]-a[1], z=b.c[2]-a[2];
    double r=std::sqrt(x*x+y*y+z*z);
    const double *q=b.q;
    double d1=0.,d2=0.;
    for(int k=1;k<4;++k) d1+=std::abs(q[k]);
    for(int k=4;k<10;++k) d2+=std::abs(q[k]);
    // Bound the third directional derivative of 1/r by 24/r^4.
    // Remainders for translated charges, dipoles and quadrupoles share
    // this derivative. Further than cutoff, each term costs <= 1e-17 a.u.
    const double residue=24*r*(d2+r*(d1*.5+r*std::abs(q[0])/6.));
    const double reach=r+std::max(std::sqrt(65.01/b.p),std::sqrt(std::sqrt(residue*1.e17)));
    if(reach>32.) {m.direct.push_back(j);return;}
    auto& root=m.roots[atom];
    root.c={a[0],a[1],a[2]};
    auto& bin=root.shells[reach<1?0:reach<2?1:reach<4?2:reach<8?3:reach<16?4:5];
    bin.cutoff2=std::max(bin.cutoff2,reach*reach);
    bin.members.push_back(j);
    double* u=bin.moment.q;
    u[0]+=q[0];
    u[1]+=q[1]+q[0]*z; u[2]+=q[2]+q[0]*y; u[3]+=q[3]+q[0]*x;
    u[4]+=q[4]+q[1]*z+.5*q[0]*z*z;
    u[5]+=q[5]+q[1]*y+q[2]*z+q[0]*y*z;
    u[6]+=q[6]+q[1]*x+q[3]*z+q[0]*x*z;
    u[7]+=q[7]+q[2]*y+.5*q[0]*y*y;
    u[8]+=q[8]+q[2]*x+q[3]*y+q[0]*x*y;
    u[9]+=q[9]+q[3]*x+.5*q[0]*x*x;
    bin.moment.trace=u[4]+u[7]+u[9];
    bin.moment.order=2;
    bin.moment.c=root.c;
    bin.moment.p=66./bin.cutoff2;
}
inline bool prepare(Model& m, int ns,const Shell* sh, int nao,const double* d,
                    const double* centers,const double* prim,const Powers* powers,Observer check) {
    std::vector<int> start{0};
    for(int i=1;i<ns;++i) if(sh[i].atom!=sh[i-1].atom) start.push_back(i);
    start.push_back(ns);
    m.roots.resize(start.size()-1);
    for (int ai=0;ai+1<(int)start.size();++ai) for(int bi=0;bi<=ai;++bi) {
        if ((bi % 32 == 0) && check((double(ai)*(ai+1)+2.*bi) /
                                    (double(start.size()-1)*start.size()))) return false;
        const double *a=centers+3*sh[start[ai]].atom, *b=centers+3*sh[start[bi]].atom;
        Vec ab={a[0]-b[0],a[1]-b[1],a[2]-b[2]};
        double r2=length2(ab);
        struct Group {int l=0; Moments h{};};
        std::map<std::pair<double,double>,Group> groups;
        for(int si=start[ai];si<start[ai+1];++si) for(int sj=start[bi];sj<=si && sj<start[bi+1];++sj) {
            const Shell &s=sh[si], &u=sh[sj];
            double top=0;
            for(int i=s.off;i<s.off+s.num;++i) for(int j=u.off;j<u.off+u.num;++j)
                top=std::max(top,std::abs(d[i*nao+j]));
            if (!top) continue;
            for(int ip=s.prim;ip<s.prim+s.count;++ip) for(int jp=u.prim;jp<u.prim+u.count;++jp) {
                const double alpha=prim[2*ip], beta=prim[2*jp], p=alpha+beta;
                double v=alpha*beta/p*r2;
                if (v>85.+(s.l+u.l)*3.) continue;
                double f=(si==sj?1.:2.)*prim[2*ip+1]*prim[2*jp+1]*std::exp(-v)*std::pow(pi/p,1.5);
                const auto key=std::make_pair(p,r2?beta/p:0.);
                auto& group=groups[key];
                group.l=std::max(group.l,s.l+u.l);
                auto axis=[&](int k){return Axis(s.l,u.l,-ab[k]*beta/p,ab[k]*alpha/p,.5/p);};
                Axis x=axis(0),y=axis(1),z=axis(2);
                for(int i=s.off;i<s.off+s.num;++i) for(int j=u.off;j<u.off+u.num;++j) {
                    double g=f*d[i*nao+j];
                    if(!g) continue;
                    auto I=powers[i],J=powers[j];
                    const double *X=x.e[I[0]][J[0]], *Y=y.e[I[1]][J[1]], *Z=z.e[I[2]][J[2]];
                    for(int r=0;r<=I[0]+J[0];++r) if (X[r])
                        for(int h=0;h<=I[1]+J[1];++h) if (Y[h]){
                            double w=g*X[r]*Y[h];
                            for(int t=0;t<=I[2]+J[2];++t) group.h[id(r,h,t)]+=w*Z[t];
                        }
                }
            }
        }
        for (auto& [key,group]:groups) {
            Vec c;
            for(int k=0;k<3;++k) c[k]=a[k]-ab[k]*key.second;
            auto old=m.products.size();
            finish_product(m,c,key.first,group.l,group.h);
            if(m.products.size()>old) {
                if(key.second<=.5) classify(m,a,ai);
                else classify(m,b,bi);
            }
        }
    }
    return true;
}

// Boys functions: positive series for the highest order followed by stable
// downward recurrence. Precompute a fine table, then Taylor-expand per point.
struct Boys {
    double tab[65*16+1][L+9];
    Boys() {
        for(int i=0;i<=65*16;++i) {
            double t=i/16., e=std::exp(-t);
            constexpr int n=L+8;
            double a=e/(2*n+1), sum=a;
            for(int j=1;j<=240;++j) {
                a*=2*t/(2*n+2*j+1); sum+=a;
                if (a<1.e-17*sum) break;
            }
            auto *row=tab[i]; row[n]=sum;
            for(int j=n;j>0;--j) row[j-1]=(2*t*row[j]+e)/(2*j-1);
        }
    }
    inline void evaluate(double r2,double p,int l,double* s) const {
        double t=p*r2;
        if(t>=65.) {
            double v=-1./r2;
            s[0]=std::sqrt(-v);
            for(int i=1;i<=l;++i) s[i]=s[i-1]*((2*i-1)*v);
        } else {
            int k=int(t*16+.5);
            double h=k/16.-t, scale=2.*std::sqrt(p/pi);
            const double *a=tab[k];
            for(int j=0;j<=l;++j,scale*=(-2*p)) {
                double y=a[j+8];
                for(int n=8;n>0;--n) y=a[j+n-1]+h*(1./n)*y;
                s[j]=scale*y;
            }
        }
    }
};
template<class F> bool parallel(int n,int batch,Observer check,F func) {
    std::atomic<int> index{0}, done{0}, completed{0};
    std::atomic<bool> cancel{false},failed{false};
    auto run=[&](){
        try {
            while(!cancel) {
                int i=index.fetch_add(batch,std::memory_order_relaxed);
                if(i>=n) break;
                const int end = std::min(n,i+batch);
                func(i,end,cancel);
                if (check.progress) completed.fetch_add(end-i,std::memory_order_relaxed);
            }
        } catch(...) {failed=true;cancel=true;}
        ++done;
    };
    // Keep a logical processor available for the GUI and progress dispatcher.
    const int cores=int(std::thread::hardware_concurrency());
    int threads=std::min({std::max(1,cores-1),24,(n+batch-1)/batch});
#ifdef OV_USE_AVX2
    // Use the OS pool so independent windows can close without DLL-owned
    // worker thread destructors running under the loader lock.
    auto work=CreateThreadpoolWork([](PTP_CALLBACK_INSTANCE,void* ctx,PTP_WORK) {
        (*static_cast<decltype(run)*>(ctx))();
    }, &run,nullptr);
    if(work) {
        for (int i=0;i<threads;++i) SubmitThreadpoolWork(work);
        while(done<threads) {
            if (check(double(completed.load(std::memory_order_relaxed))/n)) cancel=true;
            std::this_thread::sleep_for(std::chrono::milliseconds(1));
        }
        WaitForThreadpoolWorkCallbacks(work,FALSE);
        CloseThreadpoolWork(work);
        if(failed) throw std::bad_alloc();
        return !cancel;
    }
#endif
    std::vector<std::thread> pool;
    try { for(int i=0;i<threads;++i) pool.emplace_back(run); }
    catch(...) {failed=true;cancel=true;}
    while(done<(int)pool.size()) {
        if (check(double(completed.load(std::memory_order_relaxed))/n)) cancel=true;
        std::this_thread::sleep_for(std::chrono::milliseconds(2));
    }
    for(auto& w:pool) w.join();
    if(failed) throw std::bad_alloc();
    return !cancel;
}

inline bool electrostatic(const Model& m,int n,const double* pts,double* out,Observer check) {
    static const Boys boys;
    return parallel(n,128,check,[&](int begin,int end,const std::atomic<bool>& cancel){
#ifdef OV_USE_AVX2
        if(m.fast) {field4(m,&boys.tab[0][0],begin,end,pts,out,cancel);return;}
#endif
        for(size_t j=0;j<m.products.size();++j) {
            if(!(j%128) && cancel) return;
            const auto& b=m.products[j];
            auto q=b.q;
            for(int i=begin;i<end;++i) {
                const double x=b.c[0]-pts[3*i], y=b.c[1]-pts[3*i+1], z=b.c[2]-pts[3*i+2];
                double s[L+1],r2=x*x+y*y+z*z;
                if (b.order<=2 && r2*b.p>=65.) {
                    double k=1./r2;
                    double phi=q[0];
                    if(b.order>=1) phi-=k*(q[1]*z+q[2]*y+q[3]*x);
                    if(b.order==2) {
                        phi+=3*k*k*(z*(q[4]*z+q[5]*y+q[6]*x)+y*(q[7]*y+q[8]*x)+x*x*q[9]);
                        phi-=k*b.trace;
                    }
                    out[i]-=phi*std::sqrt(k);
                    continue;
                }
                boys.evaluate(r2,b.p,b.order,s);
                double v=q[0]*s[0];
                if(b.order>=1) v+=s[1]*(q[1]*z+q[2]*y+q[3]*x);
                if(b.order>=2) v+=s[2]*(z*(q[4]*z+q[5]*y+q[6]*x)+y*(q[7]*y+q[8]*x)+x*x*q[9]);
                if(b.order>=2) v+=s[1]*b.trace;
                if(b.first!=b.end) {
                    double X[L+1]={1,x},Y[L+1]={1,y},Z[L+1]={1,z};
                    for(int l=2;l<=b.order;++l) {X[l]=X[l-1]*x;Y[l]=Y[l-1]*y;Z[l]=Z[l-1]*z;}
                    for(size_t a=b.first;a<b.end;++a) {
                        auto& t=m.terms[a];
                        v+=t.weight*s[t.n]*X[t.i]*Y[t.j]*Z[t.k];
                    }
                }
                out[i]-=v;
            }
        }
    });
}

// Evaluate short regular runs by the exact Gaussian ratio recurrence.
// Reseed every 16 samples to bound accumulated roundoff. Narrow products
// use direct exponentials (the ratio could overflow for very tight shells).
inline void axis_exp(double *values,int i,int end,double offset,double step,double p) {
    if(end-i<8 || p*step*step>1.) {
        for(;i<end;++i) {double x=offset+step*i;values[i]=std::exp(-p*x*x);}
        return;
    }
    const double delta=std::exp(-2*p*step*step);
    while(i<end) {
        const int stop=std::min(i+16,end);
        const double x=offset+step*i;
        double value=std::exp(-p*x*x), ratio=std::exp(-p*step*(2*x+step));
        for(;i<stop;++i) {values[i]=value;value*=ratio;ratio*=delta;}
    }
}

// Separable polynomials on local grid boxes. No grid × AO or grid × MO array.
// Upper bounds on spatial tiles, never corner samples. A positive isovalue
// can only cross cells adjacent to tiles whose envelope reaches the threshold.
// A halo covers the six-point interpolation stencil and central differences.
struct Strip {int lo,hi;};
inline std::vector<Strip> support(const Model& m,const int* shape,const double* origin,
                                  double step,double level,Observer check) {
    constexpr int tile=8;
    int n[3];for(int k=0;k<3;++k) n[k]=(shape[k]+tile-1)/tile;
    const double unit=step*tile;
    if (level<=0 || size_t(n[0])*n[1]*n[2]>2000000u) return {};
    std::vector<double> upper(size_t(n[0])*n[1]*n[2]);
    double tail=level*.01/std::max<size_t>(1,m.products.size());
    std::vector<double> v[3];
    for(int k=0;k<3;++k) v[k].resize(n[k]);
    for(size_t i=0;i<m.products.size();++i) {
        if(!(i%1024) && check(double(i)/m.products.size())) return {};
        auto& b=m.products[i];
        double amp=m.amplitude[i];
        if(amp<tail) continue;
        double radius=std::sqrt(std::log(amp/tail)/(.95*b.p));
        int lo[3],hi[3];
        for(int k=0;k<3;++k) {
            double c=b.c[k]-origin[k];
            lo[k]=std::max(0,int((c-radius)/unit));
            hi[k]=std::min(n[k],int((c+radius)/unit)+1);
            for(int j=lo[k];j<hi[k];++j) {
                double delta=std::max(0.,std::abs(c-(j+.5)*unit)-.5*unit);
                v[k][j]=std::exp(-.95*b.p*delta*delta);
            }
        }
        for(int x=lo[0];x<hi[0];++x) for(int y=lo[1];y<hi[1];++y) {
            double a=amp*v[0][x]*v[1][y];
            if(a<tail) continue;
            double *u=upper.data()+(x*n[1]+y)*n[2];
            for(int z=lo[2];z<hi[2];++z) u[z]+=a*v[2][z];
        }
    }
    std::vector<Strip> strips(size_t(shape[0])*shape[1],Strip{shape[2],0});
    for(int x=0;x<n[0];++x) for(int y=0;y<n[1];++y) for(int z=0;z<n[2];++z) {
        if(upper[(x*n[1]+y)*n[2]+z]<.98*level) continue;
        for(int i=std::max(0,x*tile-4);i<std::min(shape[0],(x+1)*tile+4);++i)
            for(int j=std::max(0,y*tile-4);j<std::min(shape[1],(y+1)*tile+4);++j){
                auto& row=strips[i*shape[1]+j];
                row.lo=std::min(row.lo,z*tile-4);
                row.hi=std::max(row.hi,(z+1)*tile+4);
            }
    }
    return strips;
}

inline bool grid(const Model& m,const int* shape,const double* origin,double step,
                 double* out,Observer check,double level=0.) {
    const double band=level>0. ? .17 : 0.;
    const auto strips=support(m,shape,origin,step,level,check.interval(0.,band));
    if(check(band)) return false;
    const int nx=shape[0],ny=shape[1],nz=shape[2];
    return parallel(nx,4,check.interval(band,1.),[&](int begin,int end,const std::atomic<bool>& cancel){
        std::vector<double> ez(nz), dz(nz), ey(ny);
        for(size_t j=0;j<m.products.size();++j) {
            if(!(j%64) && cancel) return;
            auto& b=m.products[j];
            double r=std::sqrt(b.radius2);
            double dx=origin[0]-b.c[0],dy=origin[1]-b.c[1],z0=origin[2]-b.c[2];
            if(dx+step*begin>r || dx+step*(end-1)<-r || dy>r || dy+step*(ny-1)<-r ||
               z0>r || z0+step*(nz-1)<-r) continue;
            int y0=std::max(0,int((-r-dy)/step)), y1=std::min(ny,int((r-dy)/step)+1);
            int k0=std::max(0,int((-r-z0)/step)), k1=std::min(nz,int((r-z0)/step)+1);
            for(int k=k0;k<k1;++k) dz[k]=z0+step*k;
            axis_exp(ez.data(),k0,k1,z0,step,b.p);
            axis_exp(ey.data(),y0,y1,dy,step,b.p);
            for(int i=begin;i<end;++i) {
                double x=dx+step*i;
                if(x*x>b.radius2) continue;
                double ex=std::exp(-b.p*x*x);
                double yz[L+1][L+1]{}, X[L+1]={1,x};
                for(int n=2;n<=b.order;++n) X[n]=X[n-1]*x;
                for(size_t a=m.offsets[j];a<m.offsets[j+1];++a) {
                    auto& t=m.density[a];
                    yz[t.k][t.j]+=X[t.i]*t.weight;
                }
                for(int h=y0;h<y1;++h){
                    double y=dy+step*h;
                    if (x*x+y*y>b.radius2) continue;
                    double xy=ex*ey[h], c[L+1];
                    if(b.order==0) c[0]=yz[0][0]*xy;
                    else if(b.order==1) {
                        c[0]=(yz[0][0]+y*yz[0][1])*xy;
                        c[1]=yz[1][0]*xy;
                    } else if(b.order==2) {
                        c[0]=(yz[0][0]+y*(yz[0][1]+y*yz[0][2]))*xy;
                        c[1]=(yz[1][0]+y*yz[1][1])*xy;
                        c[2]=yz[2][0]*xy;
                    } else for(int k=0;k<=b.order;++k){
                        double v=yz[k][b.order-k];
                        for(int l=b.order-k-1;l>=0;--l) v=v*y+yz[k][l];
                        c[k]=v*xy;
                    }
                    double *row=out+((size_t)i*ny+h)*nz;
                    double span=std::sqrt(b.radius2-x*x-y*y > 0 ? b.radius2-x*x-y*y : 0.);
                    int lo=std::max(k0,int((-span-z0)/step)),hi=std::min(k1,int((span-z0)/step)+1);
                    if(!strips.empty()) {
                        auto span=strips[i*ny+h];
                        lo=std::max(lo,span.lo); hi=std::min(hi,span.hi);
                    }
                    if(lo>=hi) continue;
#ifdef OV_USE_AVX2
                    if(m.fast && b.order<=4) {
                        density4(row+lo,dz.data()+lo,ez.data()+lo,hi-lo,c,b.order);
                        continue;
                    }
#endif
                    if(b.order==0) {
                        for(int k=lo;k<hi;++k) row[k]+=c[0]*ez[k];
                        continue;
                    }
                    if(b.order<=2) {
                        if(b.order==1) c[2]=0;
                        for(int k=lo;k<hi;++k) row[k]+=((c[2]*dz[k]+c[1])*dz[k]+c[0])*ez[k];
                        continue;
                    }
                    for(int k=lo;k<hi;++k) {
                        double v=c[b.order];
                        for(int l=b.order-1;l>=0;--l) v=v*dz[k]+c[l];
                        row[k]+=v*ez[k];
                    }
                }
            }
        }
    });
}
} // namespace ovfield

static void* create_field(int ns,const ovfield::Shell* sh,int nao,const double* d,
        const double* centers,const double* prim,const ovfield::Powers* powers,
        double* count,ovfield::Observer check) noexcept {
    try {
        auto m=std::make_unique<ovfield::Model>();
        if(!ovfield::prepare(*m,ns,sh,nao,d,centers,prim,powers,check)) return nullptr;
        m->fast=ovfield::simd();
        *count=m->electrons;
        return m.release();
    } catch(...) {return nullptr;}
}
OV_ISO_EXPORT void* ov_field_new(int ns,const ovfield::Shell* sh,int nao,const double* d,
        const double* centers,const double* prim,const ovfield::Powers* powers,
        double* count,ovfield::Check check) noexcept {
    return create_field(ns,sh,nao,d,centers,prim,powers,count,check);
}
OV_ISO_EXPORT void* ov_field_new_progress(int ns,const ovfield::Shell* sh,int nao,const double* d,
        const double* centers,const double* prim,const ovfield::Powers* powers,
        double* count,ovfield::Tracked check) noexcept {
    return create_field(ns,sh,nao,d,centers,prim,powers,count,check);
}
OV_ISO_EXPORT void ov_field_free(ovfield::Model* m) noexcept { delete m; }
OV_ISO_EXPORT int ov_field_grid(const ovfield::Model* m,const int* shape,const double* origin,
        double step,double* out,ovfield::Check check) noexcept {
    try {return ovfield::grid(*m,shape,origin,step,out,check);} catch(...){return 0;}
}
OV_ISO_EXPORT int ov_field_band(const ovfield::Model* m,const int* shape,const double* origin,
        double step,double* out,ovfield::Check check,double level) noexcept {
    try {return ovfield::grid(*m,shape,origin,step,out,check,level);} catch(...){return 0;}
}
OV_ISO_EXPORT int ov_field_esp(const ovfield::Model* m,int n,const double* pts,
        double* out,ovfield::Check check) noexcept {
    try {return ovfield::electrostatic(*m,n,pts,out,check);} catch(...){return 0;}
}

OV_ISO_EXPORT int ov_field_grid_progress(const ovfield::Model* m,const int* shape,const double* origin,
        double step,double* out,ovfield::Tracked check,double level) noexcept {
    try {return ovfield::grid(*m,shape,origin,step,out,check,level);} catch(...){return 0;}
}
OV_ISO_EXPORT int ov_field_esp_progress(const ovfield::Model* m,int n,const double* pts,
        double* out,ovfield::Tracked check) noexcept {
    try {return ovfield::electrostatic(*m,n,pts,out,check);} catch(...){return 0;}
}

// Borrow immutable arrays for the duration of a synchronous OpenCL dispatch.
// The owner remains alive in Python until the command queue is drained.
OV_ISO_EXPORT int ov_field_arrays(const ovfield::Model* m, const void **data, size_t* lengths) noexcept {
    if (sizeof(ovfield::Product)!=152 || sizeof(ovfield::Term)!=16 || sizeof(size_t)!=8) return 0;
    static const ovfield::Boys table;
    data[0]=m->products.data(); lengths[0]=m->products.size()*sizeof(ovfield::Product);
    data[1]=m->terms.data(); lengths[1]=m->terms.size()*sizeof(ovfield::Term);
    data[2]=table.tab; lengths[2]=sizeof(table.tab);
    return 1;
}
OV_ISO_EXPORT int ov_field_simd() noexcept {return ovfield::simd();}
OV_ISO_EXPORT void ov_field_reference(ovfield::Model* m) noexcept {m->fast=false;}
OV_ISO_EXPORT size_t ov_field_bytes(const ovfield::Model* m) noexcept {
    size_t bytes=m->roots.capacity()*sizeof(ovfield::Root)+m->direct.capacity()*sizeof(unsigned)
        +m->amplitude.capacity()*sizeof(double);
    for(auto& root:m->roots) for(auto& bin:root.shells) bytes+=bin.members.capacity()*sizeof(unsigned);
    return bytes+sizeof(*m)+m->products.capacity()*sizeof(ovfield::Product)
        +(m->terms.capacity()+m->density.capacity())*sizeof(ovfield::Term)
        +m->offsets.capacity()*sizeof(size_t);
}
#else
} // namespace ovfield
#endif
