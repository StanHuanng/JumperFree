#include "controller.h"
#include <string.h>
#include <inttypes.h>

#define ALL_CLIPS ((UINT64_C(1)<<48)-1)
/* Advisory only. No thermal authorization or physical charging path. */
static const RcPolicy advisory = {3500,3700,4100,4250,30000,0};

static uint64_t clock_ms(void *context)
{
    Controller *c=context;
    uint32_t t=hw_now();
    if (t<c->last) ++c->high;
    c->last=t;
    return ((uint64_t)c->high<<32) | t;
}

static bool healthy(const RcSample *a)
{
    return a->valid && !a->estop && hw_now()-a->at<15 &&
        a->id>1990 && a->id<2100 && a->vdda>3100 && a->vdda<3500 &&
        a->v5>=4650 && a->v5<=5300 && a->vee>=-7500 && a->vee<=-6500;
}

static bool leased(Controller *c)
{
    Jf2Device *d=&c->jf;
    return d->hello && d->mode!=JF2_SAFE && d->lease_ms && !d->faults &&
        !hw_trip() && healthy(&c->sample) && clock_ms(c)-d->lease_at<d->lease_ms;
}

static bool advance(Controller *c,RcEvent event,RcPlan plan)
{
    RcSample a=c->sample;
    RcInputs in={
        .board_ok=healthy(&a),.rails_ok=healthy(&a),.fresh=hw_now()-a.at<15,
        .trip=hw_trip()!=0,.battery_ok=a.battery>=3500 && a.battery<=4200,
        .battery_mv=(uint16_t)a.battery,.current_ok=a.shunt>=0 && a.shunt<=48,
        .pg=a.pg,.fault_valid=a.pg,.fault_low=a.fault,.output_verified=c->verified,
        .busy=c->jf.lease_ms || c->job.kind || c->jf.txn.open,.ack=c->ack
    };
#if defined(RC_LOAD_TRIAL) || defined(RC_HOST_SIM)
    in.power_authorized=true; in.budget_ok=true;
#endif
    return rc_step(&c->sup,&advisory,hw_now(),in,
                   (RcCommand){event,c->sup.generation,plan});
}

static void all_open(void *ctx)
{
    Controller *c=ctx;
    if (c->job.kind==DIAGNOSTIC) diag_end(c,"aborted");
    hw_off();
    hw_lease(0,0);
    c->job.attached=0; /* matrix already held in reset */
    sense_cancel(c);
    c->sensing=c->verified=c->valid_capture=false;
    c->cold=false;
    c->playing=false;
    if (!c->closing) (void)advance(c,RC_STOP,(RcPlan){0});
    c->closing=false;
    c->phase_at=hw_now();
    for (unsigned i=0;i<48;++i) hw_led(i,0,0,0);
    memset(c->jf.leds,0,sizeof c->jf.leds);
}

static void emit(void *ctx,const uint8_t *bytes,size_t n)
{
    Controller *c=ctx;
    if (c->silent) { c->silent=false; return; }
    if (!hw_send(bytes,n)) hw_abort(HW_LINK);
}

static void led(void *ctx,uint8_t j,uint8_t r,uint8_t g,uint8_t b)
{
    (void)ctx;
    if (j<48) hw_led((unsigned)rc_led(j),r,g,b);
}

static void write_switch(void *ctx,uint8_t chip,uint8_t bus,uint8_t y,bool on)
{
    Controller *c=ctx;
    int x=rc_x(chip,bus);
    if (x<0 || !leased(c) || !hw_switch(chip,(unsigned)x,y,on)) hw_abort(HW_PIN);
}

bool signal_ready(Controller *c)
{
    if (!leased(c) || c->job.kind) return false;
    if (c->sup.state==RC_IDLE && c->sample.off) {
        if (!advance(c,RC_WORK,(RcPlan){.signals=ALL_CLIPS})) return false;
        /* No battery plan, all enables inhibited and reset confirmed. */
        c->ack=c->sup.phase;
        if (!advance(c,RC_TICK,(RcPlan){0}) || !hw_matrix()) {
            hw_abort(HW_PIN);
            return false;
        }
    }
    return c->sup.state==RC_RUN && !hw_trip();
}

static bool route(void *ctx,const uint8_t *map)
{
    Controller *c=ctx;
    if (c->sensing) {
        for (unsigned k=0;k<6;++k)
            if (map[k*16+c->feedback[0].bus] || map[k*16+c->feedback[1].bus]) return false;
    }
    return signal_ready(c) && rc_admit(&c->sup,map);
}

static bool hex_field(const char *p,unsigned digits,uint64_t *out)
{
    if (strlen(p)!=digits) return false;
    *out=0;
    for (unsigned i=0;i<digits;++i) {
        unsigned ch=(unsigned)p[i];
        if (ch>='0' && ch<='9') ch-='0';
        else if (ch>='a' && ch<='f') ch=ch-'a'+10;
        else return false;
        *out=(*out<<4)|ch;
    }
    return true;
}

static bool plan_request(Controller *c,const Jf2Request *r)
{
    Jf2Device *d=&c->jf;
    RcPlan p;
    uint64_t boot;
    uint32_t epoch;
    if (r->count!=7 || !hex_field(jf2_token(r,2),8,&boot) ||
        !jf2_uint(d,jf2_token(r,3),&epoch) ||
        !hex_field(jf2_token(r,4),12,&p.plus) || !hex_field(jf2_token(r,5),12,&p.ground) ||
        !hex_field(jf2_token(r,6),12,&p.signals) || !rc_plan_valid(p))
        return jf2_error(d,"BAD_ARG","PLAN boot epoch plus ground signals");
    if (d->boot!=boot || d->epoch!=epoch) return jf2_error(d,"EPOCH_MISMATCH","new plan required");
    if (c->sup.state!=RC_IDLE || !c->sample.off || d->txn.open || c->job.kind)
        return jf2_error(d,"BUSY","finish previous session first");
    if (!p.plus || (p.plus&(p.plus-1)) || (p.ground&(p.ground-1)))
        return jf2_error(d,"BAD_ARG","one source and one return required");
    if (!advance(c,RC_WORK,p)) return jf2_error(d,"UNSUPPORTED","power disabled or preflight failed");
    c->phase_at=hw_now();
    c->verified=false;
    jf2_append(d,"JF2 OK PWR PLAN pending=1 generation=%" PRIu32,c->sup.generation);
    return true;
}

static bool request(void *ctx,const char *tokens,size_t count)
{
    Controller *c=ctx;
    Jf2Device *d=&c->jf;
    Jf2Request r={(char *)tokens,count};
    const char *sub=count>1 ? jf2_token(&r,1) : "";
    static const char *const names[]={"LOCK","IDLE","CHARGE","BREAK","START","GROUND","VERIFY","RUN","DRAIN"};
    if (!strcmp(tokens,"MON")) {
        if (count!=1) return jf2_error(d,"BAD_ARG","MON takes no arguments");
        RcSample a=c->sample;
        uint32_t age=hw_now()-a.at;
        uint8_t any=0;
        for (unsigned i=0;i<JF2_TAG_BASE;++i) any|=d->live.bytes[i];
        /* One non-renewing snapshot. Switch state is logical, pin state is sampled. */
        jf2_append(d,"JF2 OK MON boot=%08" PRIx32 " up=%" PRIu64 " state=%s hw=%u active=%u"
                   " age=%u gap=%u ok=%u id=%u vdda=%d v5=%d vee=%d bat_mv=%d i_pin_mv=%d"
                   " pg=%u off=%u open=%u",d->boot,clock_ms(c),names[c->sup.state],
                   (unsigned)c->fault,(unsigned)hw_trip(),(unsigned)age,(unsigned)c->worst_gap,
                   (unsigned)healthy(&a),(unsigned)a.id,(int)a.vdda,(int)a.v5,(int)a.vee,
                   (int)a.battery,(int)a.shunt,(unsigned)a.pg,(unsigned)hw_off_confirmed(),(unsigned)!any);
        return true;
    }
    if (!strcmp(tokens,"SELFTEST")) {
        if (strcmp(sub,"0")) return jf2_error(d,"UNSUPPORTED","only passive check");
        if (d->faults || hw_trip() || !healthy(&c->sample) || !c->sample.off || c->sample.pg)
            return jf2_error(d,"BUSY","requires healthy idle board");
        jf2_append(d,"JF2 OK SELFTEST 0 result=pass");
        return true;
    }
    if (!strcmp(tokens,"PWR") && count==2 && !strcmp(sub,"GET")) {
        RcSample a=c->sample;
        jf2_append(d,"JF2 OK PWR GET state=%s generation=%" PRIu32 " cause=%u hw=%u fresh=%u"
                   " id=%u vdda=%d v5=%d vee=%d bat_mv=%d i_pin_mv=%d pg=%u fault_n=%u"
                   " verified=%u low_idle=%u charge=disabled temp=unknown full=unknown load=%s",
                   names[c->sup.state],c->sup.generation,(unsigned)c->sup.reason,(unsigned)c->fault,
                   (unsigned)(a.valid && hw_now()-a.at<15),(unsigned)a.id,(int)a.vdda,(int)a.v5,
                   (int)a.vee,(int)a.battery,(int)a.shunt,(unsigned)a.pg,(unsigned)!a.fault,
                   (unsigned)c->verified,(unsigned)c->sup.needs_charge,
#if defined(RC_LOAD_TRIAL) || defined(RC_HOST_SIM)
                   "bench"
#else
                   "disabled"
#endif
        );
        jf2_append(d," reset_flags=%08" PRIx32 " early_pc13=%u active=%u off=%u",
                   c->reset_flags,(unsigned)((c->early_pc>>13)&1),(unsigned)hw_trip(),(unsigned)hw_off_confirmed());
        return true;
    }
    if (!strcmp(tokens,"BOOTLED")) {
        BootLight v={0};
        if (count==7) {
            if (!leased(c) || c->sup.state!=RC_IDLE || d->txn.open || c->job.kind ||
                !hw_off_confirmed() || !c->sample.off || c->sample.pg || c->sensing)
                return jf2_error(d,"BUSY","requires idle board and lease");
            uint32_t a[6];
            for (unsigned j=0;j<6;j++) {
                if (!jf2_uint(d,jf2_token(&r,j+1),&a[j])) return false;
                if (a[j]>255) return jf2_error(d,"BAD_ARG","byte out of range");
            }
            v=(BootLight){a[0],a[1],a[2],a[3],a[4],a[5]};
            if (!boot_valid(v)) return jf2_error(d,"BAD_ARG","invalid light");
            if (!boot_save(v)) return jf2_error(d,"WRITE_FAILED","light not saved");
        } else if (count!=1) return jf2_error(d,"BAD_ARG","expected light or query");
        bool valid=boot_load(&v);
        jf2_append(d,"JF2 OK BOOTLED valid=%u mode=%u r=%u g=%u b=%u brightness=%u speed=%u",
                   (unsigned)valid,v.mode,v.r,v.g,v.b,v.brightness,v.speed);
        return true;
    }
    if (!leased(c)) return jf2_error(d,"SAFE_MODE","HELLO and LEASE required");
    if (!strcmp(tokens,"DIAG")) return diag_request(c,&r);
    if (!strcmp(tokens,"PWR")) {
        if (!strcmp(sub,"PLAN")) return plan_request(c,&r);
        if (count==2 && !strcmp(sub,"END")) {
            if (c->sup.state==RC_RUN) c->closing=advance(c,RC_FINISH,(RcPlan){0});
            else if (c->sup.state==RC_IDLE && c->sample.off) c->closing=true;
            jf2_close_session(d);
            jf2_append(d,"JF2 OK PWR END");
            return true;
        }
        return jf2_error(d,"BAD_ARG","expected GET PLAN or END");
    }
    if (d->txn.open || c->job.kind) return jf2_error(d,"BUSY","transaction or measurement active");
    return sense_request(c,&r);
}

static unsigned one_bit(uint64_t mask)
{
    unsigned j=0;
    while (j<48 && !(mask&(UINT64_C(1)<<j))) ++j;
    return j;
}

static void power_poll(Controller *c)
{
    RcSupervisor *s=&c->sup;
    RcSample a=c->sample;
    uint32_t dt=hw_now()-c->phase_at;
    bool settled=dt>=4 && a.at-c->phase_at<=dt && a.at-c->phase_at>=3;
    switch (s->state) {
    case RC_LOCK: case RC_IDLE: case RC_DRAIN:
        if (a.off && !a.pg && settled) c->ack=s->phase;
        break;
    case RC_BREAK:
        if (!c->sensing) {
            if (!settled) return;
            if (!a.off || a.pg || a.shunt>12 || !hw_matrix() ||
                !probe_on(c,&c->feedback[0],one_bit(s->plan.plus),4) ||
                !probe_on(c,&c->feedback[1],one_bit(s->plan.ground),5)) {
                hw_abort(HW_PIN); return;
            }
            c->sensing=true;
            c->phase_at=hw_now();
            return;
        }
        if (settled) {
            if (a.a<2150 || a.a>2750 || a.b<2150 || a.b>2750) { hw_abort(HW_PIN); return; }
            c->ack=s->phase;
        }
        break;
    case RC_START: if (settled && a.pg && !a.fault) c->ack=s->phase; break;
    case RC_GROUND:
        if (settled) {
            if (a.b < -100 || a.b>100 || a.a<2150 || a.a>2750) { hw_abort(HW_PIN); return; }
            c->ack=s->phase;
        }
        break;
    case RC_VERIFY: case RC_RUN:
        if (s->plan.plus && settled) {
            c->verified=a.a>=3150 && a.a<=3540 && a.b>=-100 && a.b<=100;
            c->ack=s->phase;
        }
        break;
    default: break;
    }
    RcState before=s->state;
    (void)advance(c,RC_TICK,(RcPlan){0});
    if (before==s->state) return;
    if (s->state==RC_LOCK) { hw_abort(HW_PIN); return; }
    if (s->state!=RC_RUN && s->state!=RC_IDLE && !hw_power(rc_intent(s))) hw_abort(HW_PIN);
    c->phase_at=hw_now();
}

void control_init(Controller *c,uint32_t boot,Jf2ResetCause cause)
{
    memset(c,0,sizeof *c);
    rc_init(&c->sup);
    Jf2Hw hw={.ctx=c,.set_crosspoint=write_switch,.all_open=all_open,.set_led=led,
        .now_ms=clock_ms,.route_ok=route,.request=request};
    if (!jf2_init(&c->jf,&hw,emit,c,boot,cause)) hw_abort(HW_RESET);
    c->cold=cause==JF2_RESET_POR;
}

void control_poll(Controller *c,RcSample a)
{
    Jf2Device *d=&c->jf;
    c->sample=a;
    if (a.valid) {
        uint32_t gap=a.at-c->previous_at;
        if (c->sampled && gap>c->worst_gap) c->worst_gap=gap;
        c->previous_at=a.at;
        c->sampled=true;
    }
    jf2_poll(d);
    if (!healthy(&a)) hw_abort(HW_ADC);
    if (hw_trip()) {
        c->cold=false;
        c->fault|=hw_trip();
        if (!d->hw_source) jf2_fault_hw(d,true);
        if (a.off && !a.pg && healthy(&a) && hw_now()-c->phase_at>=20) {
            hw_clear();
            if (!hw_trip()) jf2_fault_hw(d,false);
        }
        return;
    }
    if (d->faults) { c->cold=false; return; }
    if (c->cold && c->sup.state==RC_LOCK && a.off && !a.pg && hw_now()-c->phase_at>=5) {
        c->ack=c->sup.phase;
        if (advance(c,RC_ARM,(RcPlan){0}) && !d->hello && boot_load(&c->startup)
            && c->startup.mode) {
            c->playing=true;
            c->light_start=hw_now();
            c->light_tick=c->light_start-40;
        }
        c->cold=false;
    }
    power_poll(c);
    if (hw_trip()) { jf2_fault_hw(d,true); return; }
    if (c->job.kind==DIAGNOSTIC) diag_poll(c);
    else if (c->job.kind) sense_poll(c);
    if (c->playing && c->sup.state==RC_IDLE && hw_off_confirmed() &&
        hw_now()-c->light_tick>=40) {
        c->light_tick=hw_now();
        boot_frame(c->startup,c->light_tick-c->light_start);
    }
}

void control_recv(Controller *c,const uint8_t *data,size_t n)
{
    Jf2Device *d=&c->jf;
    for (size_t i=0;i<n;++i) {
        /* A passive INFO or MON during the first 5 ms must not cancel POR self-check. */
        if (data[i]=='\n' && (d->lease_ms || d->faults)) c->cold=false;
        if (data[i]=='\n' && c->pending) sense_cancel(c);
        uint64_t old=d->lease_at;
        uint32_t lease=d->lease_ms;
        jf2_feed(d,&data[i],1);
        if (c->playing && d->hello) {
            c->playing=false;
            for (unsigned j=0;j<48;j++) hw_led(j,0,0,0);
        }
        if (data[i]!='\n' || !d->lease_ms || (d->lease_at==old && lease==d->lease_ms)) continue;
        hw_lease((uint32_t)d->lease_at,d->lease_ms);
        if (c->sup.state==RC_LOCK && leased(c) && c->sample.off && !c->sample.pg) {
            c->ack=c->sup.phase;
            if (advance(c,RC_ARM,(RcPlan){0})) c->fault=0;
        } else if (c->sup.state>=RC_BREAK && c->sup.state!=RC_DRAIN) {
            /* Renew only. The state machine advances exclusively in power_poll. */
            c->sup.heartbeat=(uint32_t)d->lease_at;
        }
    }
}
