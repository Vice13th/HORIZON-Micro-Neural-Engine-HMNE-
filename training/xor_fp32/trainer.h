#pragma once
// Independent FP32 2-4-1 benchmark. Never modifies the HNN8 model.
#include <stdint.h>
#include <math.h>

namespace hmne {
constexpr unsigned count = 17;
struct Model { float w[count]; };
static_assert(sizeof(Model)==68, "requires 32-bit float");

inline float uniform(uint32_t &s) {
    s ^= s << 13;
    s ^= s >> 17;
    s ^= s << 5;
    return float(s >> 8) / 8388608.f - 1.f;
}
inline Model init(uint32_t seed) {
    Model m{};
    if (!seed) seed=1;
    for (unsigned i=0;i<8;i++) m.w[i]=uniform(seed);
    for (unsigned i=12;i<16;i++) m.w[i]=uniform(seed)*sqrtf(6.f/5.f);
    return m;
}

// Mean BCE with logits over the complete XOR truth table.
inline float evaluate(const Model &m, Model &grad, unsigned &correct) {
    grad=Model{};
    correct=0;
    float loss=0;
    for (int k=0;k<4;k++) {
        const float x=k>>1, y=k&1, target=(x!=y);
        float h[4], z=m.w[16];
        for (int j=0;j<4;j++) {
            h[j]=tanhf(x*m.w[2*j]+y*m.w[2*j+1]+m.w[8+j]);
            z+=m.w[12+j]*h[j];
        }
        const float e=expf(-fabsf(z));
        loss+=0.25f*((target ? fmaxf(-z,0.f) : fmaxf(z,0.f))+log1pf(e));
        correct+=((z>=0)==bool(target));
        const float d=0.25f*((z>=0 ? 1.f : e)/(1.f+e)-target);
        grad.w[16]+=d;
        for (int j=0;j<4;j++) {
            grad.w[12+j]+=d*h[j];
            const float a=d*m.w[12+j]*(1.f-h[j]*h[j]);
            grad.w[2*j]+=a*x;
            grad.w[2*j+1]+=a*y;
            grad.w[8+j]+=a;
        }
    }
    return loss;
}

enum class State { Running, Passed, Limit, Invalid, Cancelled };
struct Trial {
    Model model;
    unsigned epoch=0, correct=0;
    float loss=0;
    State state=State::Running;
    explicit Trial(uint32_t seed):model(init(seed)) {}
    void cancel() { if (state==State::Running) state=State::Cancelled; }
    State step() {
        if (state!=State::Running) return state;
        for (float v:model.w) if (!isfinite(v)) return state=State::Invalid;
        Model g{};
        loss=evaluate(model,g,correct);
        if (!isfinite(loss)) return state=State::Invalid;
        if (correct==4 && loss<0.05f) return state=State::Passed;
        if (epoch>=10000) return state=State::Limit;
        Model next=model;
        for (unsigned i=0;i<count;i++) {
            next.w[i]-=0.1f*g.w[i];
            if (!isfinite(next.w[i])) return state=State::Invalid;
        }
        model=next;
        ++epoch;
        return state;
    }
};
}
