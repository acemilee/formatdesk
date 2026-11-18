"""One-off CUDA driver/NVRTC probe. Does not load an OCR model."""
import ctypes as c
import json
import os
from pathlib import Path

CUDA_BIN = Path(r"C:\Program Files\NVIDIA GPU Computing Toolkit\CUDA\v12.3\bin")
HERE = Path(__file__).resolve().parent
os.environ["CUDA_CACHE_DISABLE"] = "1"

I = c.c_int
U = c.c_uint
Z = c.c_size_t
V = c.c_void_p
P = c.POINTER
CSTR = c.c_char_p
PTR = c.c_uint64

def invoke(dll, name, sig, *args):
    f = getattr(dll, name)
    f.argtypes, f.restype = sig, I
    code = f(*args)
    if code:
        raise RuntimeError(f"{name} returned {code}")

with os.add_dll_directory(str(CUDA_BIN)):
    rt = c.CDLL(str(CUDA_BIN / "nvrtc64_120_0.dll"))
    driver = c.WinDLL("nvcuda.dll")
    code = (HERE / "cuda_probe.cu").read_bytes()
    prog = V()
    invoke(rt, "nvrtcCreateProgram", [P(V), CSTR, CSTR, I, V, V], c.byref(prog), code, b"cuda_probe.cu", 0, None, None)
    try:
        flags = (CSTR * 1)(b"--gpu-architecture=compute_89")
        invoke(rt, "nvrtcCompileProgram", [V, I, P(CSTR)], prog, 1, flags)
        size = Z()
        invoke(rt, "nvrtcGetPTXSize", [V, P(Z)], prog, c.byref(size))
        ptx = c.create_string_buffer(size.value)
        invoke(rt, "nvrtcGetPTX", [V, V], prog, ptx)
    finally:
        invoke(rt, "nvrtcDestroyProgram", [P(V)], c.byref(prog))

    call = lambda name, sig, *args: invoke(driver, name, sig, *args)
    call("cuInit", [U], 0)
    device, version = I(), I()
    call("cuDriverGetVersion", [P(I)], c.byref(version))
    call("cuDeviceGet", [P(I), I], c.byref(device), 0)
    gpu = c.create_string_buffer(128)
    call("cuDeviceGetName", [V, I, I], gpu, len(gpu), device)
    context = V()
    call("cuCtxCreate_v2", [P(V), U, I], c.byref(context), 0, device)
    module, devmem = V(), PTR()
    try:
        free, total = Z(), Z()
        call("cuMemGetInfo_v2", [P(Z), P(Z)], c.byref(free), c.byref(total))
        call("cuModuleLoadData", [P(V), V], c.byref(module), ptx)
        fun = V()
        call("cuModuleGetFunction", [P(V), V, CSTR], c.byref(fun), module, b"verify")
        host = (U * 32)()
        nbytes = c.sizeof(host)
        call("cuMemAlloc_v2", [P(PTR), Z], c.byref(devmem), nbytes)
        args = (V * 1)(c.cast(c.byref(devmem), V))
        call("cuLaunchKernel", [V, U, U, U, U, U, U, U, V, P(V), P(V)], fun, 1, 1, 1, 32, 1, 1, 0, None, args, None)
        call("cuCtxSynchronize", [])
        call("cuMemcpyDtoH_v2", [V, PTR, Z], host, devmem, nbytes)
        assert list(host) == [7 * (n + 1) for n in range(32)]
        print(json.dumps({"gpu": gpu.value.decode("ascii"), "cuda_driver_api_version": version.value,
                          "compiled_arch": "compute_89", "gpu_kernel_32_values_match": True,
                          "vram_total_mib": total.value // (1 << 20), "vram_free_after_context_mib": free.value // (1 << 20)}))
    finally:
        if devmem.value:
            call("cuMemFree_v2", [PTR], devmem)
        if module.value:
            call("cuModuleUnload", [V], module)
        call("cuCtxDestroy_v2", [V], context)
