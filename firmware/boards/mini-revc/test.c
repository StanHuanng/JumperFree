#include "memory_hw.h"
#include "routing.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>

#ifdef NDEBUG
#error "Tests require assertions"
#endif
/* Artificial values only. Never a battery profile. */
static const RcPolicy p={100,200,300,400,10,50};
static const RcPlan signal={0,0,5}, powered={2,8,5};
static RcInputs in;
static RcSupervisor s;
static uint32_t now;

static bool step(RcEvent event, RcPlan plan)
{
    in.ack=s.phase;
    return rc_step(&s,&p,now,in,(RcCommand){event,s.generation,plan});
}
static void tick(uint32_t dt)
{
    now+=dt;
    (void)step(RC_TICK,(RcPlan){0});
}
static void off(void)
{
    RcIntent i=rc_intent(&s);
    assert(!i.charge && !i.boost && !i.enable && !i.select && !i.signals);
}
static void start(void)
{
    rc_init(&s);
    now=UINT32_MAX-6;
    in=(RcInputs){.board_ok=true,.rails_ok=true,.fresh=true,
        .battery_ok=true,.budget_ok=true,.thermal_ok=true,.current_ok=true,
        .power_authorized=true,.battery_mv=175};
    assert(!step(RC_WORK,signal));
    off();
    assert(step(RC_ARM,(RcPlan){0}));
    tick(0);
}
static void state_tests(void)
{
    start();
    in.busy=true; tick(10); off();
    in.busy=false; tick(1); tick(9); off();
    tick(1);
#ifdef RC_HOST_SIM
    assert(rc_intent(&s).charge);
    in.battery_mv=250; tick(1); assert(rc_intent(&s).charge);
    in.battery_mv=300; tick(1); off();
    in.battery_mv=250; tick(20); off();
    in.battery_mv=175; tick(1); tick(10); assert(rc_intent(&s).charge);
    assert(step(RC_WORK,powered)); off();
    uint32_t old=s.phase;
    tick(1); assert(rc_intent(&s).boost && !rc_intent(&s).enable);
    in.pg=true; in.fault_valid=true;
    in.ack=old;
    assert(rc_step(&s,&p,now,in,(RcCommand){0}));
    assert(s.state==RC_START);
    tick(1); assert(rc_intent(&s).enable==8 && !rc_intent(&s).signals);
    tick(1); assert(rc_intent(&s).enable==10 && !rc_intent(&s).signals);
    in.output_verified=true;
    tick(1); assert(rc_intent(&s).signals);
    in.fault_low=true; tick(1); off(); assert(s.reason==RC_POWER_BAD);
    in.fault_low=false; tick(1000); off();
    start(); tick(10); tick(50); off(); assert(s.reason==RC_TIMEOUT);
    start(); tick(10); in.thermal_ok=false; tick(1); off(); assert(s.reason==RC_CHARGE_BAD);
    start(); tick(10); in.busy=true; tick(1); off(); assert(s.state==RC_IDLE);
    start(); in.power_authorized=false; assert(!step(RC_WORK,powered)); off();
    start(); assert(step(RC_WORK,powered)); tick(1); tick(100); off();
    assert(s.reason==RC_TIMEOUT);
    start(); assert(step(RC_WORK,powered)); tick(1);
    in.pg=true; in.fault_valid=true; tick(1); tick(1); tick(1);
    off(); assert(s.reason==RC_POWER_BAD);
#else
    assert(s.needs_charge); off();
    assert(!step(RC_WORK,powered)); off();
#endif
    start();
    in.battery_ok=in.thermal_ok=in.budget_ok=false;
    tick(15); off();
    uint32_t old_gen=s.generation;
    assert(step(RC_WORK,signal)); off();
    tick(1); assert(rc_intent(&s).signals);
    assert(!rc_step(&s,&p,now,in,(RcCommand){.event=RC_RENEW,.generation=old_gen}));
    now+=4999;
    assert(!step(RC_RENEW,signal)); assert(s.reason==RC_EXPIRED); off();
    assert(step(RC_ARM,signal));
    assert(!rc_step(&s,&p,now,in,(RcCommand){RC_WORK,old_gen,signal})); off();
    assert(step(RC_WORK,signal)); tick(1); tick(4000);
    assert(step(RC_RENEW,signal)); tick(4000); assert(rc_intent(&s).signals);
    in.fresh=false; tick(1); off(); assert(s.reason==RC_UNSAFE);
    in.fresh=true; tick(100); off();
    start(); assert(step(RC_WORK,signal)); tick(1);
    assert(step(RC_STOP,signal)); off(); tick(200); off();
    start(); assert(step(RC_WORK,signal)); tick(1);
    assert(step(RC_FINISH,signal)); off(); assert(s.state==RC_DRAIN);
    assert(rc_step(&s,&p,++now,in,(RcCommand){0}));
    assert(s.state==RC_DRAIN); /* old acknowledgement cannot release */
    tick(1); assert(s.state==RC_IDLE); off();
    tick(1); tick(9); off(); tick(1);
#ifdef RC_HOST_SIM
    assert(rc_intent(&s).charge);
#else
    assert(s.needs_charge); off();
#endif
    start(); assert(step(RC_WORK,signal)); tick(1);
    assert(step(RC_FINISH,signal)); tick(100); off(); assert(s.reason==RC_TIMEOUT);
    assert(!rc_plan_valid((RcPlan){1,1,0}));
    assert(!rc_plan_valid((RcPlan){1,2,2}));
    assert(!rc_plan_valid((RcPlan){1,0,0}));
    assert(!rc_plan_valid((RcPlan){0,0,UINT64_C(1)<<48}));
    assert(!rc_plan_valid((RcPlan){0}));
}
/* Every active phase must shut down even if an acknowledgement and a
 * heartbeat arrive in the same iteration as a fault. */
static void trip_tests(void)
{
    unsigned scenarios=0;
    for (int ph=RC_IDLE;ph<=RC_DRAIN;++ph) {
#ifndef RC_HOST_SIM
        if (ph!=RC_IDLE && ph!=RC_BREAK && ph!=RC_RUN && ph!=RC_DRAIN) continue;
#endif
        for (unsigned fault=0;fault<5;++fault) {
            start();
#ifdef RC_HOST_SIM
            if (ph==RC_CHARGE) tick(10);
            if (ph>=RC_BREAK) {
                assert(step(RC_WORK,powered));
                in.pg=in.fault_valid=in.output_verified=true;
                for (int i=RC_BREAK;i<ph && i<RC_RUN;++i) tick(1);
            }
#else
            if (ph>=RC_BREAK) assert(step(RC_WORK,signal));
            if (ph>=RC_RUN) tick(1);
#endif
            if (ph==RC_DRAIN) assert(step(RC_FINISH,signal));
            assert((int)s.state==ph);
            if (fault==0) in.trip=true;
            if (fault==1) in.fresh=false;
            if (fault==2) in.board_ok=false;
            if (fault==3) in.rails_ok=false;
            (void)step(fault==4 ? RC_STOP : RC_RENEW,signal);
            off(); assert(s.state==RC_LOCK);
            in.trip=false; in.fresh=in.board_ok=in.rails_ok=true;
            tick(100); off(); assert(s.state==RC_LOCK);
            ++scenarios;
        }
    }
    printf("Interlock cases: %u\n",scenarios);
}
static void map_tests(void)
{
    static const int ax[16]={0,1,2,3,4,5,9,8,7,6,15,14,12,13,11,10};
    unsigned seen[96]={0};
    uint64_t leds=0,clips=0;
    assert(rc_clip(0,0)==20 && rc_clip(1,0)==40);
    assert(rc_led(20)==23 && rc_led(40)==24);
    assert(rc_x(6,0)<0 && rc_x(0,16)<0 && rc_clip(2,0)<0 && rc_led(48)<0);
    for (int j=0;j<48;++j) {
        int c=rc_clip(j/24,j%24), l=rc_led(c);
        assert(c>=0 && c<48 && l>=0 && l<48);
        clips|=UINT64_C(1)<<c;
        leds|=UINT64_C(1)<<l;
        for (int b=0;b<16;++b) assert(rc_x(j/8,b)==(j<24 ? b : ax[b]));
        for (int sel=0;sel<2;++sel) {
            uint8_t frame[12];
            uint64_t bit=UINT64_C(1)<<j;
            assert(rc_frame((RcIntent){.boost=true,.select=sel?bit:0,.enable=sel?0:bit},frame));
            unsigned count=0;
            for (int i=0;i<96;++i) if (frame[i/8]&(1u<<(i%8))) {
                ++count; ++seen[i];
            }
            assert(count==1);
        }
    }
    assert(leds==(UINT64_C(1)<<48)-1 && clips==leds);
    for (int i=0;i<96;++i) assert(seen[i]==1);
    uint8_t f[12];
    assert(!rc_frame((RcIntent){.boost=true,.select=1,.enable=1},f));
    assert(!memcmp(f,(uint8_t[12]){0},12));
}

/* Wire the real JF2 parser to the supervisor, with a memory-only backend. */
static Jf2Device dev;
static MemoryHw mem;
static void (*raw_open)(void *);
static int checks, fail_at, delay_at;
static bool permit(void *ctx, const uint8_t *map)
{
    assert(ctx==&mem);
    ++checks;
    if (checks==delay_at) mem.now+=5000;
    return checks!=fail_at && rc_admit(&s,map);
}
static void all_open(void *ctx)
{
    raw_open(ctx);
    (void)step(RC_STOP,signal);
}
static void send(const char *request, const char *want)
{
    memory_clear_responses(&mem);
    jf2_feed(&dev,(const uint8_t*)request,strlen(request));
    assert(mem.response_count==1 && memory_matches(&mem,&dev));
    const char *reply=(const char *)mem.responses[0];
    if (!strstr(reply,want)) fprintf(stderr,"%s -> %s, wanted %s\n",request,reply,want);
    assert(strstr(reply,want));
}
static void session(void)
{
    checks=fail_at=delay_at=0;
    memory_hw_init(&mem);
    Jf2Hw hw=memory_hw_binding(&mem);
    hw.route_ok=permit;
    raw_open=hw.all_open;
    hw.all_open=all_open;
    rc_init(&s);
    assert(jf2_init(&dev,&hw,memory_emit,&mem,1,JF2_RESET_POR));
    send("JF2 HELLO 2 1\n","board=mini-revc ");
    send("JF2 TXN BEGIN 1 0 1\n","SAFE_MODE");
    send("JF2 LEASE 0\n","BAD_ARG");
    send("JF2 LEASE 5001\n","BAD_ARG");
    send("JF2 LEASE 5000\n","OK LEASE");
    start(); assert(step(RC_WORK,signal)); tick(1);
    send("JF2 TXN BEGIN 1 0 1\n","OK TXN BEGIN");
    send("JF2 TXN ADD 1 0 +6:1:6@1\n","BAD_ARG");
    send("JF2 TXN ADD 1 0 +6:1:7@1\n","BAD_ARG");
}
static void commit(const char *want)
{
    char cmd[80];
    snprintf(cmd,sizeof cmd,"JF2 TXN COMMIT 1 1 %08x\n",
            (unsigned)jf2_operations_crc(dev.txn.ops,dev.txn.count));
    send(cmd,want);
}
static void protocol_tests(void)
{
    session();
    send("JF2 TXN ADD 1 0 +0:1:0@1\n","OK TXN ADD"); commit("OK TXN COMMIT");
    assert(mem.points[0][1][0] && checks==2);
    mem.now=4000; send("JF2 PING 7\n","OK PING");
    mem.now=8999; send("JF2 INFO\n","state=ARMED");
    mem.now=9000; send("JF2 INFO\n","state=SAFE");
    assert(dev.faults==1 && !mem.points[0][1][0] && !dev.lease_ms); off();
    session();
    send("JF2 TXN ADD 1 0 +0:1:1@1\n","OK TXN ADD"); commit("COMMIT_INTERRUPTED");
    assert(checks==1 && dev.faults==4); off();
    session(); fail_at=2;
    send("JF2 TXN ADD 1 0 +0:1:0@1\n","OK TXN ADD"); commit("COMMIT_INTERRUPTED");
    assert(dev.faults==4 && !mem.points[0][1][0]); off();
    session(); delay_at=2;
    send("JF2 TXN ADD 1 0 +0:1:0@1\n","OK TXN ADD"); commit("COMMIT_INTERRUPTED");
    assert(dev.faults==1 && !mem.points[0][1][0]); off();
    session(); delay_at=1;
    memory_clear_log(&mem);
    send("JF2 TXN ADD 1 0 +0:1:0@1\n","OK TXN ADD"); commit("COMMIT_INTERRUPTED");
    assert(dev.faults==1 && mem.log_count==1 && mem.log[0].kind==MEMORY_ALL_OPEN); off();
    session();
    send("JF2 TXN ADD 1 0 +0:1:0@1\n","OK TXN ADD"); commit("OK TXN COMMIT");
    send("JF2 HELLO 2 2\n","OK HELLO");
    assert(!mem.points[0][1][0] && !dev.lease_ms); off();
    send("JF2 LEASE 5000\n","OK LEASE");
    send("JF2 TXN BEGIN 2 2 2\n","OK TXN BEGIN");
    send("JF2 TXN ADD 2 0 +0:1:0@1 +0:2:0@1\n","OK TXN ADD");
    char cmd[80];
    snprintf(cmd,sizeof cmd,"JF2 TXN COMMIT 2 1 %08x\n",
            (unsigned)jf2_operations_crc(dev.txn.ops,dev.txn.count));
    send(cmd,"SAFETY_SHORT");
    send("JF2 SW ALLOPEN\n","OK SW ALLOPEN"); off();
}
static void wire_compatibility(void)
{
    /* Independent CRC reference and wire formatting, all legal points/tags. */
    assert(jf2_crc32("123456789",9,0)==UINT32_C(0xcbf43926));
    for (unsigned j=0;j<48;++j) for (unsigned bus=0;bus<16;++bus)
        for (unsigned tag=0;tag<16;++tag) {
            Jf2Op op={j/8,bus,j%8,tag};
            char buf[20];
            if (tag) snprintf(buf,sizeof buf,"+%u:%u:%u@%u\n",j/8,bus,j%8,tag);
            else snprintf(buf,sizeof buf,"-%u:%u:%u\n",j/8,bus,j%8);
            uint32_t crc=UINT32_MAX;
            for (size_t i=0;buf[i];++i) {
                crc^=(unsigned char)buf[i];
                for (unsigned k=0;k<8;++k) crc=(crc>>1)^((crc&1)?UINT32_C(0xedb88320):0);
            }
            assert(jf2_operations_crc(&op,1)==~crc);
        }
    puts("PASS 12288 canonical operation CRC checks");
}

int main(void)
{
    wire_compatibility();
    map_tests(); state_tests(); trip_tests(); protocol_tests();
    puts("PASS Rev C: map, supervisor, JF2 interlocks");
    return 0;
}
