#include "controller.h"
#include <inttypes.h>
#include <string.h>

/* One task per controller, no step driven by Host timing. All exits use this path. */
static bool release_source(void)
{
    hw_drive_off();
    hw_drive_guard(false);
    return hw_sources_off();
}

void diag_end(Controller *c,const char *result)
{
    RcDiagnostic *p=&c->diag;
    RcJob *j=&c->job;
    if (j->kind!=DIAGNOSTIC) return;
    if (!release_source()) hw_abort(HW_PIN);
    if (j->dma) { hw_cancel(); j->dma=false; }
    if (p->bridge && !hw_trip() && !hw_switch(6,j->probe[0].bus,6,false)) hw_abort(HW_PIN);
    p->bridge=false;
    while (j->attached) {
        --j->attached;
        if (!hw_trip()) probe_off(&j->probe[j->attached]);
    }
    p->released=hw_sources_off() && !hw_trip();
    p->result=p->released ? result : "unconfirmed";
    j->kind=NONE;
    if (!p->released) hw_abort(HW_PIN);
}

static bool receipt(Controller *c)
{
    RcDiagnostic *p=&c->diag;
    Jf2Device *d=&c->jf;
    jf2_append(d,"JF2 OK DIAG id=%u boot=%08" PRIx32 " epoch=%u result=%s released=%u n=%u",
               (unsigned)p->id,d->boot,(unsigned)p->epoch,p->result,p->released,p->stage);
    for (unsigned k=0;k<p->stage;++k)
        jf2_append(d," v%u=%d t%u=%u",k,p->mv[k],k,(unsigned)p->at[k]);
    if (p->action==PULSE)
        jf2_append(d," sum=%u lo=%u hi=%u vdda=%d duty=%u",(unsigned)p->sum,
                   p->minimum,p->maximum,p->vdda,p->value);
    if (p->action==ADDRESS)
        jf2_append(d," address=%u",p->value);
    return true;
}

/* Resolve occupied signal buses before connecting any probe. */
static int bus_of(Controller *c,unsigned j,unsigned *used)
{
    int bus=-1;
    for (unsigned k=0;k<6;++k) for (unsigned b=0;b<16;++b) {
        unsigned bits=c->jf.live.bytes[k*16+b];
        if (bits) *used|=1u<<b;
        if (k==j/8 && (bits&(1u<<(j%8)))) bus=(int)b;
    }
    return bus;
}

bool diag_request(Controller *c,const Jf2Request *r)
{
    Jf2Device *d=&c->jf;
    RcDiagnostic *p=&c->diag;
    const char *op=r->count>1 ? jf2_token(r,1) : "";
    if (!strcmp(op,"CAPS") && r->count==2) {
        jf2_append(d,"JF2 OK DIAG next=%u bias_ms=4 timeout_ms=32 pwm_hz=10000 duty_min=50 duty_max=950 i2c=address",
                   (unsigned)(p->id+1));
        return true;
    }
    uint32_t id,epoch,a,boot;
    if (r->count<3 || !jf2_uint(d,jf2_token(r,2),&id) || !id)
        return jf2_error(d,"BAD_ARG","expected task id");
    if ((!strcmp(op,"GET") || !strcmp(op,"CANCEL")) && r->count==3) {
        if (id!=p->id) return jf2_error(d,"BAD_ARG","unknown task");
        if (!strcmp(op,"CANCEL")) diag_end(c,"cancelled");
        return receipt(c);
    }
    RcAction action;
    uint32_t b=0,value=0;
    if (!strcmp(op,"BIAS") && r->count==6) action=WEAK;
    else if (!strcmp(op,"I2C") && r->count==8 && jf2_uint(d,jf2_token(r,6),&b) && b<48 &&
             jf2_uint(d,jf2_token(r,7),&value) && value>=8 && value<=119) action=ADDRESS;
    else if (!strcmp(op,"PWM") && r->count==7 && jf2_uint(d,jf2_token(r,6),&value) &&
             value>=50 && value<=950) action=PULSE;
    else return jf2_error(d,"BAD_ARG","unsupported diagnostic");
    if (!jf2_uint(d,jf2_token(r,3),&boot) || boot!=d->boot ||
        !jf2_uint(d,jf2_token(r,4),&epoch) || epoch!=d->epoch ||
        !jf2_uint(d,jf2_token(r,5),&a) || a>=48)
        return jf2_error(d,"BAD_ARG","invalid task or stale layout");
    if (id==p->id && epoch==p->epoch && a==p->clip && p->second==b &&
        p->action==action && p->value==value) return receipt(c);
    if (id!=p->id+1 || d->txn.open || c->job.kind || c->sensing || c->sample.pg ||
        c->sup.plan.plus || !hw_sources_off()) return jf2_error(d,"BUSY","diagnostic unavailable");
    unsigned used=0;
    int bus=bus_of(c,a,&used);
    if (action==PULSE && !hw_pwm_ready()) return jf2_error(d,"BUSY","timer in use");
    if (action==ADDRESS) {
        int other=bus_of(c,b,&used);
        unsigned available=0;
        for (unsigned k=0;k<16;++k) if (!(used&(1u<<k))) ++available;
        if (a==b || (bus>=0 && bus==other) || available<(unsigned)((bus<0)+(other<0)))
            return jf2_error(d,"BUSY","two independent paths required");
    }
    if ((bus<0 && used==65535u) || !signal_ready(c) || !(c->sup.plan.signals&(UINT64_C(1)<<a)))
        return jf2_error(d,"BUSY","no signal path");
    if (action==ADDRESS && !(c->sup.plan.signals&(UINT64_C(1)<<b)))
        return jf2_error(d,"BUSY","second signal unavailable");
    *p=(RcDiagnostic){.id=id,.epoch=epoch,.clip=(uint8_t)a,.result="pending",
                      .second=b,.value=value,.action=action,
                      .started=hw_now(),.last=hw_now()};
    c->job=(RcJob){.kind=DIAGNOSTIC};
    if (action==ADDRESS) {
        if (!probe_on(c,c->job.probe,a,2)) goto failed;
        ++c->job.attached;
        if (!probe_on(c,&c->job.probe[1],b,3)) goto failed;
        ++c->job.attached;
        return receipt(c);
    }
    if (!probe_on(c,c->job.probe,a,5)) goto failed;
    ++c->job.attached;
    if (!hw_switch(6,c->job.probe[0].bus,6,true)) goto failed;
    p->bridge=true;
    return receipt(c);
failed:
    hw_abort(HW_PIN);
    diag_end(c,"aborted");
    return jf2_error(d,"BUSY","probe fault");
}

static void pulse_poll(Controller *c)
{
    RcDiagnostic *p=&c->diag;
    if (!c->job.dma) {
        if (hw_now()-p->started<3) return;
        if (c->sample.b < -100 || c->sample.b > 3500) { hw_abort(HW_ADC); return; }
        p->vdda=c->sample.vdda;
        hw_drive_guard(true);
        c->valid_capture=false;
        if (!hw_pwm(p->value)) { diag_end(c,"busy"); return; }
        if (!hw_burst(&c->capture,false,200)) {
            diag_end(c,"dma"); hw_abort(HW_DMA); return;
        }
        c->job.dma=true;
        p->last=hw_now();
        return;
    }
    int done=hw_complete();
    if (!done && hw_now()-p->last<3) return;
    if (done==1 && !hw_pwm_finish()) { hw_abort(HW_TIMER); diag_end(c,"timer"); return; }
    diag_end(c,done==1?"ok":"dma");
    if (done!=1) { hw_abort(HW_DMA); return; }
    p->minimum=4095;
    for (unsigned k=0;k<256;++k) {
        unsigned v=c->capture.pairs[k]>>16;
        if (v>4095) { hw_abort(HW_ADC); p->result="range"; return; }
        if (v<p->minimum) p->minimum=v;
        if (v>p->maximum) p->maximum=v;
        p->sum+=v;
    }
}

void diag_poll(Controller *c)
{
    RcDiagnostic *p=&c->diag;
    uint32_t now=hw_now(),dt=now-p->last;
    if (hw_trip() || c->sample.pg || c->sensing || c->jf.epoch!=p->epoch ||
        !c->jf.lease_ms || now-p->started>=32 || dt>=8) {
        diag_end(c,"interrupted");
        hw_abort(HW_TIMER);
        return;
    }
    if (p->action==PULSE) { pulse_poll(c); return; }
    if (dt<4 || c->sample.at-p->last<4 || c->sample.at-p->last>dt) return;
    if (p->action==ADDRESS) {
        hw_drive_guard(true);
        int ack=hw_address(p->value);
        diag_end(c,ack<0?"conflict":ack?"ack":"nack");
        if (ack<0) hw_abort(HW_PIN);
        return;
    }
    p->mv[p->stage]=c->sample.b;
    p->at[p->stage]=now-p->started;
    ++p->stage;
    p->last=now;
    if (c->sample.b < -100 || c->sample.b > 3500) {
        diag_end(c,"range");
        hw_abort(HW_ADC);
    } else if (p->stage==5) {
        diag_end(c,"ok");
    } else if (p->stage==1 || p->stage==3) {
        hw_drive_guard(true);
        hw_bias(p->stage==1 ? -1 : 1);
    } else if (!release_source()) {
        hw_abort(HW_PIN);
        diag_end(c,"unconfirmed");
    }
}
