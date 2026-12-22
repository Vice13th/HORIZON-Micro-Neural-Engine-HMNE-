#include "xor_fp32/trainer.h"
#include <cstdio>
#include <cassert>
#include <cstring>
using namespace hmne;

// Independent double-precision objective with +/- class sign.
double ref(const Model &m,int index,double offset) {
    auto w=[&](int i){return double(m.w[i])+(index==i?offset:0);};
    double bce=0;
    for (int a=0;a<2;a++) for (int b=0;b<2;b++) {
        double z=w(16);
        for (int j=0;j<4;j++) z+=w(12+j)*tanh(w(8+j)+a*w(2*j)+b*w(2*j+1));
        bce+=log1p(exp(a==b ? z : -z))/4;
    }
    return bce;
}
int main() {
    unsigned pass=0;
    double worst=0;
    for (unsigned s=1;s<=20;s++) {
        Trial t(s), repeat(s);
        Model g{};
        unsigned n;
        float start=evaluate(t.model,g,n);
        assert(fabs(start-ref(t.model,-1,0))<1e-5);
        for (unsigned i=0;i<count;i++) {
            const double fd=(ref(t.model,i,1e-5)-ref(t.model,i,-1e-5))/2e-5;
            const double err=fabs(fd-g.w[i]);
            worst=fmax(worst,err);
            assert(err<=1e-5 || err<=1e-3*fabs(fd));
        }
        while (t.step()==State::Running) {}
        while (repeat.step()==State::Running) {}
        assert(t.epoch==repeat.epoch && !memcmp(&t.model,&repeat.model,sizeof(Model)));
        assert(fabs(t.loss-ref(t.model,-1,0))<1e-5);
        pass+=(t.state==State::Passed);
        printf("%u %u %.7f %.7f %u\n",s,t.epoch,start,t.loss,t.correct);
    }
    Trial bad(1);
    bad.model.w[0]=NAN;
    assert(bad.step()==State::Invalid && !bad.epoch);
    Trial stop(2);
    stop.cancel();
    assert(stop.step()==State::Cancelled && !stop.epoch);
    Trial bound(3);
    bound.epoch=10000;
    assert(bound.step()==State::Limit);
    printf("passed=%u/20 gradients=340 max_abs_error=%.9g\n",pass,worst);
    return pass<19;
}
