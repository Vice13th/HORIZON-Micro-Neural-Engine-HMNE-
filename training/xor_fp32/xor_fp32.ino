// Standalone bench only. No flash writes, no transport, no production model.
#include "trainer.h"
static unsigned seed=1, passed=0;
static hmne::Trial trial(1);
static uint32_t started;
static float initial;
void setup() {
    Serial.begin(115200);
    Serial.println("seed,epochs,start_loss,end_loss,correct,state,elapsed_ms,min_heap,stack_watermark");
}
void loop() {
    if (seed>20) { delay(100); return; }
    if (!trial.epoch) {
        started=millis();
        hmne::Model g{};
        unsigned n;
        initial=hmne::evaluate(trial.model,g,n);
    }
    if (Serial.available() && Serial.read()=='q') {
        trial.cancel();
        Serial.println("cancelled");
        seed=21;
        return;
    }
    if (millis()-started>=30000u) trial.cancel();
    for (unsigned i=0;i<8 && trial.state==hmne::State::Running;i++) trial.step();
    if (trial.state!=hmne::State::Running) {
        passed+=(trial.state==hmne::State::Passed);
        Serial.printf("%u,%u,%.7f,%.7f,%u,%u,%lu,%u,%u\n",seed,trial.epoch,
            initial,trial.loss,trial.correct,unsigned(trial.state),
            (unsigned long)(millis()-started),unsigned(ESP.getMinFreeHeap()),
            unsigned(uxTaskGetStackHighWaterMark(nullptr)));
        if (++seed<=20) trial=hmne::Trial(seed);
        else Serial.printf("passed=%u/20\n",passed);
    }
    delay(1);
}
