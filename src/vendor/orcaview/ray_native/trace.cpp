// CPU renderer for the Python viewer. The C ABI accepts immutable, owned NumPy buffers.
// No Qt, file access, external renderer or global scene state.
#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <vector>
#include <numeric>
#include <memory>
#include <stdexcept>

#ifdef _WIN32
#define OV extern "C" __declspec(dllexport)
#else
#define OV extern "C" __attribute__((visibility("default")))
#endif

namespace {
struct V {
    float x,y,z;
    float operator[](int i) const {return i==0?x:(i==1?y:z);}
    V operator+(V b) const {return {x+b.x,y+b.y,z+b.z};}
    V operator-(V b) const {return {x-b.x,y-b.y,z-b.z};}
    V operator*(float t) const {return {x*t,y*t,z*t};}
    V operator*(V b) const {return {x*b.x,y*b.y,z*b.z};}
    V operator/(float t) const {return *this*(1.f/t);}
};
V lo(V a,V b){return {std::min(a.x,b.x),std::min(a.y,b.y),std::min(a.z,b.z)};}
V hi(V a,V b){return {std::max(a.x,b.x),std::max(a.y,b.y),std::max(a.z,b.z)};}
float dot(V a,V b){return a.x*b.x+a.y*b.y+a.z*b.z;}
V cross(V a,V b){return {a.y*b.z-a.z*b.y,a.z*b.x-a.x*b.z,a.x*b.y-a.y*b.x};}
V unit(V a){return a/std::sqrt(std::max(1.e-20f,dot(a,a)));}
float sat(float x){return std::clamp(x,0.f,1.f);}
V read(const float *a){return {a[0],a[1],a[2]};}
// These two illustration materials use the same display-space "over" as GL.
// Return to linear RGB before sampling/averaging; never encode alpha itself.
float displayChannel(float x) {
    x=sat(x);
    return x<=.0031308f?12.92f*x:1.055f*std::pow(x,1.f/2.4f)-.055f;
}
float linearChannel(float x) {
    x=sat(x);
    return x<=.04045f?x/12.92f:std::pow((x+.055f)/1.055f,2.4f);
}
V displayColor(V c){return {displayChannel(c.x),displayChannel(c.y),displayChannel(c.z)};}
V linearColor(V c){return {linearChannel(c.x),linearChannel(c.y),linearChannel(c.z)};}

// Flags in the existing float slot: clipping (1), single visible ESP layer (2), material (bits 2-3), optical profile (4-5).
struct Vertex {
    V p,n,rgb; float opacity, spec, gloss, flags;
    bool clipped() const {return (int(flags)&1)!=0;}
    int material() const {return (int(flags)>>2)&3;}
    int profile() const {return (int(flags)>>4)&3;}
    bool contour() const {return (int(flags)&2)!=0;}
};
static_assert(sizeof(Vertex)==13*sizeof(float));
struct Face {uint32_t a,b,c;};
struct Box {
    V bottom={1.e30f,1.e30f,1.e30f},top={-1.e30f,-1.e30f,-1.e30f};
    void add(V a){bottom=lo(bottom,a);top=hi(top,a);}
    bool hit(V o,V inv,float stop) const {
        V u=(bottom-o)*inv,v=(top-o)*inv;
        V a=lo(u,v),b=hi(u,v);
        return std::max(std::max(a.x,a.y),std::max(a.z,0.f))<=std::min(std::min(b.x,b.y),std::min(b.z,stop));
    }
};
struct Node {Box box;int start=0,count=0,right=0,axis=0;};
struct Hit {int id=-1;float t=1.e12f,u=0,v=0;};
struct Random {
    uint32_t x;
    float value(){ x^=x<<13; x^=x>>17;x^=x<<5;return (x>>8)*(1.f/16777216.f);}
};
// The same projected edge is evaluated in opposite orders on neighbouring
// triangles. This avoids isolated holes along thin isosurface triangles.
// See Woop, Benthin & Wald, JCGT 2(1), 2013.
struct RayPlane {
    int x,y,z;
    double sx,sy,iz;
    explicit RayPlane(V d) {
        z=std::abs(d.x)>std::abs(d.y)?0:1;
        if(std::abs(d.z)>std::abs(d[z])) z=2;
        x=(z+1)%3; y=(z+2)%3;
        iz=1./double(d[z]);
        sx=d[x]*iz; sy=d[y]*iz;
    }
    bool intersect(V o,V a,V b,V c,float& u,float& v,float& t) const {
        struct Point {double x,y,z;};
        auto screen=[&](V p) {
            double h=double(p[z])-o[z];
            return Point{(double(p[x])-o[x])-h*sx,(double(p[y])-o[y])-h*sy,h};
        };
        Point A=screen(a), B=screen(b), C=screen(c);
        double wa=B.x*C.y-B.y*C.x, wb=C.x*A.y-C.y*A.x, wc=A.x*B.y-A.y*B.x;
        if((wa<0 || wb<0 || wc<0) && (wa>0 || wb>0 || wc>0)) return false;
        double den=wa+wb+wc;
        if(den==0.) return false;
        u=float(wb/den); v=float(wc/den);
        t=float(iz*(wa*A.z+wb*B.z+wc*C.z)/den);
        return true;
    }
};
struct Scene {
    const Vertex *p;
    const Face *f;
    std::vector<Node> tree;
    std::vector<int> order;
    std::vector<V> centers;
    V normal;
    float clip;
    int build(int start,int end) {
        Node n;
        Box c;
        int id=int(tree.size());
        tree.push_back(n);
        for(int k=start;k<end;k++){
            int i=order[k];Face t=f[i];
            n.box.add(p[t.a].p);n.box.add(p[t.b].p);n.box.add(p[t.c].p);
            c.add(centers[i]);
        }
        if(end-start<=6){ n.start=start;n.count=end-start; }
        else {
            V d=c.top-c.bottom;
            int axis=d.x>d.y?(d.x>d.z?0:2):(d.y>d.z?1:2);
            int mid=(start+end)/2;
            std::nth_element(order.begin()+start,order.begin()+mid,order.begin()+end,
                [this,axis](int a,int b){return centers[a][axis]<centers[b][axis];});
            n.axis=axis;
            build(start,mid);
            n.right=build(mid,end);
        }
        tree[id]=n;
        return id;
    }
    Scene(const Vertex *vertices,int nv,const Face *faces,int nt,const float* plane):
        p(vertices),f(faces),order(nt),centers(nt),normal(read(plane)),clip(plane[3]){
        lighting.resize(nv);
        std::iota(order.begin(),order.end(),0);
        for(int k=0;k<nt;k++){
            Face t=f[k];
            if(t.a>=uint32_t(nv)||t.b>=uint32_t(nv)||t.c>=uint32_t(nv)) throw std::invalid_argument("face");
            centers[k]=(p[t.a].p+p[t.b].p+p[t.c].p)/3.f;
        }
        tree.reserve(nt);
        build(0,nt);
        centers.clear(); centers.shrink_to_fit();
    }
    Hit hit(V o,V d,float max_t=1.e10f,bool shadow=false,bool skipContour=false,const RayPlane* plane=nullptr) const {
        auto inv=[](float v){return std::abs(v)<1.e-18f?std::copysign(1.e18f,v):1.f/v;};
        V inverse={inv(d.x),inv(d.y),inv(d.z)};
        Hit h; h.t=max_t;
        int todo[64]={0},size=1;
        while(size){
            int id=todo[--size];
            const Node &n=tree[id];
            if(!n.box.hit(o,inverse,h.t))continue;
            if(!n.count) {
                bool rev=d[n.axis]<0;
                todo[size++]=rev?id+1:n.right;
                todo[size++]=rev?n.right:id+1;
                continue;
            }
            for(int k=n.start;k<n.start+n.count;k++) {
                int i=order[k];Face tri=f[i];
                const Vertex &a=p[tri.a];
                if(skipContour && a.contour())continue;
                float u,v,dist;
                if(plane) {
                    if(!plane->intersect(o,a.p,p[tri.b].p,p[tri.c].p,u,v,dist)) continue;
                } else {
                    V e1=p[tri.b].p-a.p,e2=p[tri.c].p-a.p;
                    V q=cross(d,e2);float det=dot(e1,q);
                    if(std::abs(det)<1.e-12f)continue;
                    float rdet=1.f/det;
                    V t=o-a.p;
                    u=dot(t,q)*rdet;
                    if(u<0||u>1)continue;
                    V r=cross(t,e1);v=dot(r,d)*rdet;
                    if(v<0||u+v>1)continue;
                    dist=dot(r,e2)*rdet;
                }
                if(dist<.00002f||dist>=h.t)continue;
                if(a.clipped() && dot(normal,o+d*dist)>clip)continue;
                h={i,dist,u,v};
                if(shadow && a.opacity>=.999f)return h;
            }
        }
        return h;
    }
    struct Lighting {
        // Unshadowed fraction of the sky and projected area of the key light.
        float sky=1.f, direct=1.f;
    };
    struct Material { float ambient=1, ao=.36f, outline=.06f, transmission=0; };
    std::array<Material,4> materials{};
    std::vector<Lighting> lighting;

    // Samples lie on a cosine-weighted hemisphere (ambient) or a luminous
    // disk (key). A different azimuth at each vertex breaks up banding.
    static V spiral(V t,V b,int i,int count,float rotation) {
        float phi=rotation+2.39996323f*i;
        float r=std::sqrt((i+.5f)/count);
        return t*(r*std::cos(phi))+b*(r*std::sin(phi));
    }
    float visibility(V o,V d,float range,bool ambient,bool skipMap) const {
        float weight=1.f;
        float travelled=0.f;
        for(int layer=0; layer<6 && weight>.005f && travelled<range; ++layer) {
            Hit h=hit(o,d,range-travelled,!ambient,skipMap);
            if(h.id<0) break;
            const auto& a=p[f[h.id].a];
            skipMap |= a.contour();
            travelled+=h.t+.00025f;
            const float ratio=travelled/range;
            const float fade=ambient ? sat(1.f-ratio*ratio) : 1.f;
            weight*=1.f-a.opacity*fade;
            if(a.opacity>=.999f) break;
            o=o+d*(h.t+.00025f);
        }
        return weight;
    }
    void illuminate(V light,int begin,int end,int samples) {
        const int skyCount=samples==64?96:(samples==16?40:16);
        const int keyCount=samples==64?36:(samples==16?16:8);
        V tx=unit(cross(light,std::abs(light.z)>.9f?V{1,0,0}:V{0,0,1}));
        V ty=cross(light,tx);
        for(int i=begin;i<end;++i) {
            const auto& v=p[i];
            if (v.spec<0 || v.opacity<=0) continue;
            auto& dst=lighting[i];
            const auto& material=materials[v.material()];
            const V n=unit(v.n);
            V t=unit(cross(n,std::abs(n.z)<.91f?V{0,0,1}:V{1,0,0}));
            V b=cross(n,t);
            const V offset=v.p+n*.0014f;
            // The ESP map is an overlay. It must not cast a second, opaque
            // shadow on the skeleton seen through the map.
            const bool skipMap=v.material()==0;
            Random rng{(uint32_t(i)+1)*0x9e3779b9u|1u};
            const float angle=rng.value()*6.28318531f;
            if(material.ao>0) {
                float sum=0;
                for(int j=0;j<skyCount;++j) {
                    auto disk=spiral(t,b,j,skyCount,angle);
                    auto d=disk+n*std::sqrt(sat(1.f-dot(disk,disk)));
                    sum+=visibility(offset,d,3.6f,true,skipMap);
                }
                dst.sky=sum/skyCount;
            }
            float integral=0.f, total=0.f;
            if(dot(light,n)>-.34f) {
                for(int j=0;j<keyCount;++j) {
                    V dir=unit(light+spiral(tx,ty,j,keyCount,angle)*.33f);
                    float cosine=dot(n,dir);
                    if(cosine<=0) continue;
                    total+=cosine;
                    integral+=cosine*visibility(offset,dir,1.e5f,false,skipMap);
                }
            }
            dst.direct=total>.0001f ? integral/total : 1.f;
        }
    }
    void filter_lighting(int nv,int samples) {
        // Short-range, normal-aware smoothing of illumination ONLY. No
        // displacement, RGB filtering, sign mixing or silhouette changes.
        struct Gather { float weight=0, sky=0, direct=0; };
        std::vector<Gather> g(nv);
        for(int i=0;i<(int)order.size();++i) {
            Face face=f[i];
            auto edge=[&](int a,int b) {
                float w=sat(dot(p[a].n,p[b].n));
                if(w<.65f) return;
                float r2=dot(p[a].p-p[b].p,p[a].p-p[b].p);
                w=w*w*w*w/(1.f+28.f*r2);
                auto add=[&](int j,int k){
                    g[j].weight+=w;
                    g[j].sky+=w*lighting[k].sky;
                    g[j].direct+=w*lighting[k].direct;
                };
                add(a,b);
                add(b,a);
            };
            edge(face.a,face.b);
            edge(face.b,face.c);
            edge(face.c,face.a);
        }
        for(int i=0;i<nv;++i) {
            auto& v=lighting[i];
            float w=g[i].weight;
            if(w<=0) continue;
            float s=samples>=64?.55f:.68f;
            v.sky+=(g[i].sky/w-v.sky)*s;
            v.direct+=(g[i].direct/w-v.direct)*s*.82f;
        }
    }
    V radiance(V o,V d,V light,V up,V right,float &alpha) const {
        float remain=1.f;
        bool mapped=false;
        bool displayBlend=false;
        bool frontOrbital=false;
        RayPlane plane(d);
        V rgb={};
        for(int layer=0;layer<24&&remain>.001f;++layer){
            Hit h=hit(o,d,1.e10f,false,mapped,&plane);
            if(h.id<0)break;
            Face tri=f[h.id];
            const auto &a=p[tri.a],&b=p[tri.b],&c=p[tri.c];
            mapped |= a.contour();
            float w=1.f-h.u-h.v;
            V n=unit(a.n*w+b.n*h.u+c.n*h.v);
            V point=o+d*h.t;
            o=point+d*.00025f;
            bool back=dot(n,d)>0;
            if(a.material()==1 && a.opacity<.999f) {
                // A translucent lobe has an entry and an exit. Apply its
                // requested opacity once. Keep exposed backs of clipped lobes.
                if(back && frontOrbital) {frontOrbital=false;continue;}
                frontOrbital=!back;
            }
            if(back)n=n*(-1.f);
            V color=a.rgb*w+b.rgb*h.u+c.rgb*h.v;
            float opacity=a.opacity*w+b.opacity*h.u+c.opacity*h.v;
            bool asDisplay=false;
            if(a.spec>=0){
                const auto& mat=materials[a.material()];
                const auto &la=lighting[tri.a],&lb=lighting[tri.b],&lc=lighting[tri.c];
                float sky=la.sky*w+lb.sky*h.u+lc.sky*h.v;
                float key=la.direct*w+lb.direct*h.u+lc.direct*h.v;
                const float nv=sat(-dot(n,d)), nl=dot(n,light);
                const float facing=sat(.5f+.5f*dot(n,up));
                const float fill=sat(.5f+.5f*dot(n,right));
                const float rim=(1.f-nv)*(1.f-nv);
                const float occ=1.f-sat(mat.ao*2.12f)*(1.f-sky);
                // Analytic studio lobes. Visibility is integrated over a disk
                // independently of subpixel sampling, so flat areas stay clean.
                float diffuse=.5f*(nl+std::sqrt(nl*nl+.047f));
                float hkey=sat(dot(n,unit(light-d)));
                float gloss=std::max(4.f,a.gloss);
                float edge=sat(dot(n,unit(up*.52f+right*.95f+d*.12f)));
                V second=unit(d*(-1.6f)+up*.52f+right*.98f);
                float fillHighlight=std::pow(sat(dot(n,second)),1.25f*gloss);
                if(a.material()==0 && a.profile()==3) {
                    // Compact reflections on the optional presentation skeleton.
                    float x=dot(n,right), y=dot(n,up);
                    auto bead=[&](float u,float v){
                        return std::pow(sat(x*u+y*v+nv*std::sqrt(1.f-u*u-v*v)),49.f);
                    };
                    float lobe=.80f*bead(-.36f,.60f)+.69f*bead(.36f,.45f)
                               +.64f*bead(-.45f,-.44f)+.78f*bead(0.f,0.f);
                    float shade=(.205f*mat.ambient+.435f*nv+.515f*diffuse*(.65f+.35f*key))
                                *(.70f+.30f*occ);
                    color=lo(displayColor(color)*shade+V{1,1,1}*(1.33f*a.spec*lobe),V{1,1,1});
                    asDisplay=true;
                } else if(a.contour() && a.material()==2 && a.profile()!=0) {
                    bool clear=a.profile()==1;
                    float p=opacity>=.995f?1.f:sat(opacity);
                    float face=std::pow(p,clear?2.28f:1.38f);
                    float grazing=1.f-std::pow(1.f-p,15.f);
                    float angle=sat(1.f-nv*nv);
                    float rimBlend=clear?std::pow(angle,1.73f):.62f*(1.f-std::pow(nv,14.f))+.38f*angle;
                    float coverage=face+(grazing-face)*rimBlend;
                    opacity=p+(coverage-p)*sat(mat.transmission);
                    float x=dot(n,right),y=dot(n,up);
                    float sun=sat(nl);
                    float shade;
                    if(clear) {
                        shade=.78f*mat.ambient+.42f*nv+.36f*sun+.18f*x*y;
                        shade*=1.f-.31f*mat.outline*std::pow(1.f-nv,6.f);
                    } else {
                        shade=.285f*mat.ambient+(1.13f-.665f*nv)*nv+.082f*sun
                              +.28f*y*y+.15f*y+.28f*x*y-.105f*x;
                        shade*=1.f-.48f*mat.outline*std::pow(1.f-nv,1.5f);
                    }
                    shade=std::max(.01f,shade)*occ;
                    float led=std::pow(sat((.36f*x+.54f*y+.76f*nv)*1.0006f),4.f*gloss);
                    float bounce=std::pow(sat((-.37f*x+.69f*y+.62f*nv)*1.0013f),4.f*gloss);
                    float gleam=(1.04f*led+.96f*bounce+.21f*std::pow(sat(dot(n,second)),2.3f*gloss))
                                *a.spec/.65f;
                    if(clear) {
                        float kicker=sat(-.43f*x-.75f*y+.50f*nv);
                        gleam+=.55f*std::pow(kicker,3.f*gloss)*a.spec/.65f;
                    }
                    color=lo(displayColor(color)*shade,V{1,1,1});
                    gleam=std::min(.82f,gleam);
                    color=color*(1.f-gleam)+V{1,1,1}*gleam;
                    asDisplay=true;
                } else if(a.contour() && a.material()==2) {
                    // High-key map lighting in linear RGB; no extra back layer.
                    float indirect=mat.ambient*(.355f+.115f*nv+.105f*facing+.07f*dot(n,right));
                    float lightness=indirect*(.50f+.50f*occ)+.435f*diffuse*(.36f+.64f*key)
                                    +.065f*fill+.05f*edge;
                    float falloff=1.f-(.16f+.56f*mat.outline)*rim;
                    float g=12.f+1.5f*gloss;
                    float coat=std::sqrt(sat(a.spec/.65f));
                    float reflection=std::pow(hkey,1.55f*g)+.11f*std::pow(hkey,.26f*g);
                    float shine=std::min(.82f,.62f*coat*(reflection*key+.18f*fillHighlight)*(.60f+.40f*occ));
                    float panel=sat(dot(n,unit(right*.81f+up*.42f-d*.40f)));
                    float glint=.34f*coat*std::pow(panel,18.f+.12f*g)
                                +.075f*rim*(.4f+.6f*facing)*sat(a.spec*24.f);
                    color=color*(std::clamp(lightness,.13f,1.02f)*falloff*(1.f-shine))
                        +V{1,1,1}*shine+V{.79f,.89f,1.f}*glint;
                    if(opacity<.995f) {
                        opacity+=opacity*(1.f-opacity)*mat.transmission*(1.24f*(1.f-nv*nv)-.22f);
                        opacity=sat(opacity+(1.f-opacity)*shine*.53f);
                    }
                } else {
                    float bounce=mat.ambient*(.068f+.134f*nv+.144f*facing+.089f*fill);
                    float shade=bounce*occ+.70f*key*diffuse*(.63f+.37f*occ);
                    float outline=1.f-.9f*mat.outline*rim;
                    float glint=std::pow(hkey,gloss*.82f)+.19f*std::pow(hkey,gloss*.16f);
                    float sheen=std::pow(edge,16.f)*(.18f+.37f*rim)+.12f*rim*facing;
                    float spec=a.spec*(.94f*glint*key+.23f*fillHighlight+sheen)*(.32f+.68f*occ);
                    color=(color*shade+V{1,1,1}*spec)*outline;
                    if(opacity<.999f && mat.transmission>0) {
                        opacity=sat(opacity*(1.f-.25f*mat.transmission*nv*nv)
                                    +opacity*(1.f-opacity)*mat.transmission*rim);
                    }
                }
            }
            if(asDisplay && !displayBlend) {
                displayBlend=true;
                if(remain<1.f)rgb=displayColor(rgb/(1.f-remain))*(1.f-remain);
            } else if(displayBlend && !asDisplay)color=displayColor(color);
            rgb=rgb+color*(opacity*remain);
            remain*=1-opacity;
        }
        alpha=1-remain;
        if(displayBlend && alpha>0.f)return linearColor(rgb/alpha)*alpha;
        return rgb;
    }
};
}

OV int ov_esp_profiles(){return 1;}
OV void *ov_scene(const Vertex *verts,int nv,const Face *faces,int nt,const float *plane) {
    if(!verts||!faces||!plane||nv<=0||nt<=0)return nullptr;
    try{return new Scene(verts,nv,faces,nt,plane);}catch(...){return nullptr;}
}
OV void ov_free(void *scene){delete static_cast<Scene*>(scene);}
OV int ov_light_setup(void* scene,const float* params){
    if(!scene || !params) return 0;
    auto& bvh=*static_cast<Scene*>(scene);
    for(int i=0;i<4;++i) {
        const float* t=params+4*i;
        bvh.materials[i]={std::clamp(t[0],0.f,2.f),sat(t[1]),sat(t[2]),sat(t[3])};
    }
    return 1;
}
OV int ov_light_batch(void* scene,const float* camera,int begin,int end,int samples){
    if(!scene || !camera || begin<0 || end<begin) return 0;
    auto& bvh=*static_cast<Scene*>(scene);
    if(size_t(end)>bvh.lighting.size()) return 0;
    bvh.illuminate(unit(read(camera+12)),begin,end,samples);
    return 1;
}
OV int ov_light_finish(void* scene,int samples){
    if(!scene) return 0;
    auto& bvh=*static_cast<Scene*>(scene);
    try {
        bvh.filter_lighting(int(bvh.lighting.size()),samples);
        return 1;
    } catch(...) {return 0;}
}
OV int64_t ov_tile(void *scene,const float *camera,int width,int height,int x0,int y0,int x1,int y1,
                   int samples,float *output) {
    auto &bvh=*static_cast<Scene*>(scene);
    V base=read(camera),dx=read(camera+3),dy=read(camera+6),origin=read(camera+9),light=unit(read(camera+12));
    bool perspective=camera[15]>0;
    const V up=unit(dy)*(-1.f),right=unit(dx);
    int64_t used=0;
    for(int y=y0;y<y1;y++)for(int x=x0;x<x1;x++){
        V sum={}, avg={};
        float alpha=0,avgAlpha=0,m2=0;
        int count=0;
        // Each 4, 16 and 64 sample prefix covers one point per cell
        // of the corresponding nested lattice, independent of tile order.
        Random r{(uint32_t(y*width+x)+1)*0x9e3779b9u|1u};
        const int scramble=int(64*r.value());
        for(int k=0;k<samples;k++){
            int s=k^scramble;
            int ix=((s&1)<<2)|((s>>1)&2)|((s>>4)&1);
            int iy=((s&2)<<1)|((s>>2)&2)|((s>>5)&1);
            float u=(float(x)+(ix+r.value())*.125f)/float(width);
            float v=(float(y)+(iy+r.value())*.125f)/float(height);
            V pixel=base+dx*u+dy*v;
            V o=perspective?origin:pixel+origin;
            float a;
            V col=bvh.radiance(o,unit(perspective ? pixel-o : origin*(-1.f)),light,up,right,a);
            sum=sum+col;alpha+=a;count++;
            V delta=col-avg;
            avg=avg+delta/float(count);
            float da=a-avgAlpha;avgAlpha+=da/count;
            m2+=dot(delta,col-avg)+da*(a-avgAlpha);
            if(count==4 && alpha==0 && samples<64)break;
            if((count==4 && samples<=16) || count==16){
                if(m2<.000045f*(count-1))break;
            }
        }
        float *dst=output+4*(y*width+x);
        dst[0]=sum.x/count;dst[1]=sum.y/count;dst[2]=sum.z/count;dst[3]=alpha/count;
        used+=count;
    }
    return used;
}
