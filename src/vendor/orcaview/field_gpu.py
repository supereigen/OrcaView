"""Optional, double-precision OpenCL target evaluation with a checked CPU fallback.

Only system OpenCL is loaded. The kernel receives immutable Gaussian products
and the same Boys table used on CPU. It does not receive file paths or input text.
"""
from __future__ import annotations

import ctypes as ct
from contextlib import ExitStack
from functools import lru_cache
import sys
import threading
from time import perf_counter
import weakref
from .device_budget import scratch

import numpy as np
from core.cancellation import checkpoint

_KERNEL = r"""
#pragma OPENCL EXTENSION cl_khr_fp64 : enable
typedef struct {
    double x, y, z, p, radius2;
    int order;
    ulong first, end;
    double q[10], trace;
} Product;
typedef struct { uchar x,y,z,n; double weight; } Term;
__kernel void potential(__global const Product *b, __global const Term *terms,
                        __global const double *tab, __global const double *xyz,
                        __global double *out, uint begin, uint end, uint chunk) {
    size_t idx = get_global_id(0);
    double3 pos=vload3(idx,xyz);
    begin += get_global_id(1)*chunk;
    end = min(begin+chunk,end);
    double value=0.;
    for (uint j=begin;j<end;++j) {
        __global const Product *r=b+j;
        double x=r->x-pos.x,y=r->y-pos.y,z=r->z-pos.z;
        double r2=x*x+y*y+z*z, t=r2*r->p;
        double s[9];
        int order=r->order;
        if (t>=65.) {
            s[0]=1./sqrt(r2);
            for(int k=1;k<=order;++k) s[k]=s[k-1]*((1.-2.*k)/r2);
        } else {
            int slot=(int)(16.*t+0.5);
            double delta=slot/16.-t, gain=2.*sqrt(r->p/3.14159265358979323846);
            for(int k=0;k<=order;++k) {
                __global const double *f=tab+slot*17+k;
                double a=f[8];
                #pragma unroll
                for (int i=8;i>0;--i) a=f[i-1]+delta*(1./i)*a;
                s[k]=a*gain;
                gain*=-2.*r->p;
            }
        }
        double v=s[0]*r->q[0];
        if(order>=1) v+=s[1]*(r->q[1]*z+r->q[2]*y+r->q[3]*x);
        if(order>=2) v+=s[1]*r->trace+s[2]*(z*(r->q[4]*z+r->q[5]*y+r->q[6]*x)
                          +y*(r->q[7]*y+r->q[8]*x)+x*x*r->q[9]);
        if(order>2) {
            double X[9]={1.,x},Y[9]={1.,y},Z[9]={1.,z};
            for(int k=2;k<=order;++k){X[k]=X[k-1]*x;Y[k]=Y[k-1]*y;Z[k]=Z[k-1]*z;}
            for(ulong a=r->first;a<r->end;++a){
                Term h=terms[a];
                v+=h.weight*s[h.n]*X[h.x]*Y[h.y]*Z[h.z];
            }
        }
        value-=v;
    }
    out[idx+get_global_size(0)*get_global_id(1)]+=value;
}
"""


class BackendError(RuntimeError):
    pass


def _ok(code):
    if code:
        raise BackendError(code)


P, I, U, S, Q = ct.c_void_p, ct.c_int, ct.c_uint, ct.c_size_t, ct.c_uint64


class _Runtime:
    def __init__(self):
        if sys.platform != "win32" or ct.sizeof(P)!=8:
            raise BackendError()
        dll = ct.WinDLL("OpenCL.dll", winmode=0x800)
        self.resources = ExitStack()
        self.lock = threading.Lock()
        self.resident = None
        self.uploads = 0
        self.device_rates = {}
        for name, result, params in (
            ("GetPlatformIDs", I, (U,P,P)), ("GetDeviceIDs", I,(P,Q,U,P,P)),
            ("GetDeviceInfo",I,(P,U,S,P,P)), ("CreateContext",P,(P,U,P,P,P,P)),
            ("CreateCommandQueue",P,(P,P,Q,P)), ("CreateProgramWithSource",P,(P,U,P,P,P)),
            ("BuildProgram",I,(P,U,P,P,P,P)), ("CreateKernel",P,(P,ct.c_char_p,P)),
            ("CreateBuffer",P,(P,Q,S,P,P)), ("SetKernelArg",I,(P,U,S,P)),
            ("EnqueueNDRangeKernel",I,(P,P,U,P,P,P,U,P,P)), ("Finish",I,(P,)),
            ("EnqueueReadBuffer",I,(P,P,U,S,S,P,U,P,P)),
        ):
            proc=getattr(dll,"cl"+name)
            proc.argtypes=params
            proc.restype=result
            setattr(self,name,proc)
        for name in ("Context","CommandQueue","Program","MemObject","Kernel"):
            release=getattr(dll,"clRelease"+name)
            release.argtypes=(P,)
            release.restype=I
            setattr(self,"release"+name,release)
        self.device=P(self._fp64_device())
        try:
            self.ctx=self.create(self.resources,"Context",None,1,ct.byref(self.device),None,None)
            src=ct.c_char_p(_KERNEL.encode("ascii"))
            self.program=self.create(self.resources,"ProgramWithSource",self.ctx,1,ct.byref(src),None)
            _ok(self.BuildProgram(self.program,1,ct.byref(self.device),None,None,None))
        except Exception:
            self.resources.close()
            raise

    def _fp64_device(self):
        platforms=(P*32)()
        _ok(self.GetPlatformIDs(len(platforms),platforms,None))
        for platform in filter(None,platforms):
            devices=(P*16)()
            if self.GetDeviceIDs(platform,4,len(devices),devices,None):
                continue
            for device in filter(None,devices):
                flags=Q()
                if not self.GetDeviceInfo(device,0x1032,8,ct.byref(flags),None) and flags.value:
                    return device
        raise BackendError()

    def create(self,stack,kind,*args):
        code=I()
        handle=getattr(self,"Create"+kind)(*args,ct.byref(code))
        _ok(code.value)
        if not handle:
            raise BackendError()
        release={"Buffer":"MemObject","ProgramWithSource":"Program"}.get(kind,kind)
        stack.callback(getattr(self,"release"+release),handle)
        return handle

    def run(self,field,pts,out,progress=None):
        # Only one active queue. Competing documents immediately use the CPU.
        if not self.lock.acquire(blocking=False):
            raise BackendError()
        try:
            return self._compute(field,pts,out,progress)
        finally:
            self.lock.release()

    def _compute(self,field,pts,out,progress=None):
        pointers,lengths=(P*3)(),(S*3)()
        view=field.api.ov_field_arrays
        view.argtypes=[P,P,P]
        if not view(field.ptr,pointers,lengths) or not lengths[0] or sum(lengths)>384*1024**2:
            raise BackendError()
        with ExitStack() as stack:
            queue=self.create(stack,"CommandQueue",self.ctx,self.device,0)
            kernel=self.create(stack,"Kernel",self.program,b"potential")
            def arg(i,value):
                _ok(self.SetKernelArg(kernel,i,ct.sizeof(value),ct.byref(value)))
            count=lengths[0]//152
            chunk=max(32,min(256,4_000_000//len(out)))
            tiles=max(1,min(32,(count+chunk-1)//chunk,32_000_000//(chunk*len(out))))
            partial=np.zeros((tiles,len(out)))
            # One upload per immutable field. The weak reference avoids
            # retaining the Python model and the OS budget caps VRAM use.
            if self.resident is not None and self.resident[0]() is not field:
                self.resident[1].close()
                self.resident=None
            if self.resident is None:
                with ExitStack() as keep:
                    if not scratch.claim(self,sum(lengths)):
                        raise BackendError()
                    keep.callback(scratch.release,self)
                    buffers=[]
                    for address,size in zip(pointers,lengths):
                        if not size:
                            address,size=pointers[2],16
                        buffers.append(self.create(keep,"Buffer",self.ctx,36,size,address))
                    self.resident=(weakref.ref(field),keep.pop_all(),buffers)
                    self.uploads+=1
            if not scratch.claim(stack,pts.nbytes+partial.nbytes):
                raise BackendError()
            stack.callback(scratch.release,stack)
            buffers=list(self.resident[2])
            buffers.append(self.create(stack,"Buffer",self.ctx,36,pts.nbytes,pts.ctypes.data))
            buffers.append(self.create(stack,"Buffer",self.ctx,33,partial.nbytes,partial.ctypes.data))
            for i,handle in enumerate(buffers):
                arg(i,P(handle))
            # Keep each dispatch bounded so a desktop GPU stays responsive.
            block=chunk*tiles
            arg(7,U(chunk))
            for start in range(0,count,block):
                checkpoint()
                arg(5,U(start))
                arg(6,U(min(start+block,count)))
                groups=min(tiles,(count-start+chunk-1)//chunk)
                _ok(self.EnqueueNDRangeKernel(queue,kernel,2,None,(S*2)(len(out),groups),None,0,None,None))
                if (start//block)%4==3:
                    _ok(self.Finish(queue))
                    if progress:
                        progress(min(start+block,count)/count)
            _ok(self.EnqueueReadBuffer(queue,buffers[-1],1,0,partial.nbytes,partial.ctypes.data,0,None,None))
            out += partial.sum(axis=0)


@lru_cache(maxsize=1)
def _runtime():
    try:
        return _Runtime()
    except (OSError,AttributeError,BackendError):
        return None


def checked_esp(field, points, *, adaptive=False, progress=None):
    """Fail closed to a full CPU calculation on unsupported drivers or bad results."""
    reached = 0.

    def segment(lo, hi):
        if not progress:
            return None
        def report(fraction):
            nonlocal reached
            reached = max(reached, lo+(hi-lo)*fraction)
            progress(reached)
        return report

    pts=np.ascontiguousarray(points,dtype="d")
    # Avoid driver initialization for small jobs. Calibrate using the actual
    # device, order distribution and FP64 kernel; never rank by clock speed.
    if adaptive and len(pts)<2048:
        return field.esp(pts, progress=segment(reached,1.)),"cpu"
    runtime=_runtime()
    if runtime is not None and len(pts):
        checkpoint()
        try:
            if adaptive:
                size_class=(len(pts).bit_length(),field.nbytes.bit_length())
                if size_class not in runtime.device_rates:
                    probe=pts[::max(1,len(pts)//4096)][:4096].copy()
                    t=perf_counter()
                    reference=field.esp(probe, progress=segment(0.,.08))
                    cpu=perf_counter()-t
                    gpu_values=field.nuclear(probe)
                    t=perf_counter()
                    runtime.run(field,probe,gpu_values, **({"progress":segment(.08,.16)} if progress else {}))
                    gpu=perf_counter()-t
                    if not np.allclose(reference,gpu_values,rtol=0,atol=1.e-10):
                        raise BackendError()
                    runtime.device_rates[size_class]=gpu/max(cpu,1.e-9)
                # The first dispatch includes fixed costs for a small batch.
                if runtime.device_rates[size_class] > min(3.,len(pts)/4096):
                    return field.esp(pts, progress=segment(reached,1.)),"cpu"
            out=field.nuclear(pts)
            runtime.run(field,pts,out, **({"progress":segment(reached,.96)} if progress else {}))
            indices=np.linspace(0,len(out)-1,min(24,len(out)),dtype=int)
            if np.isfinite(out).all() and np.allclose(out[indices],field.esp(pts[indices]),rtol=0,atol=1.e-10):
                return out,"gpu"
        except (BackendError,AttributeError,OSError,MemoryError):
            pass
    return field.esp(pts, progress=segment(reached,1.)),"fallback"
