extern "C" __global__ void verify(unsigned int *out) {
    out[threadIdx.x] = (threadIdx.x + 1) * 7;
}