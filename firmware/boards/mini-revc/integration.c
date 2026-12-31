#include "controller.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include <time.h>
#include <stdlib.h>

#ifdef NDEBUG
#error "Keep assertions on"
#endif
#ifdef _WIN32
/* Avoid interactive assertion dialogs in unattended regression runs. */
#undef assert
#define assert(x) do { if (!(x)) { fprintf(stderr,"line %d: %s\n",__LINE__,#x); exit(1); } } while (0)
#endif
static Controller c;
static uint32_t ms,trip;
static bool active,points[7][16][8],boost;
static uint64_t load;
static char reply[1026];
static unsigned total,checks;
static int dma;
static int bias;
static bool driving, bad_release;
static unsigned duty;
static bool led_busy;
static int address_result=1;
bool hw_pwm_ready(void) { return !led_busy && !duty; }
bool hw_pwm(unsigned v) { if (!hw_pwm_ready()) return false; duty=v; return true; }
bool hw_pwm_finish(void) { return duty!=0 && !hw_trip(); }
int hw_address(unsigned address) { assert(address>=8 && address<=119); return address_result; }
void hw_drive_off(void) { bias=0; duty=0; }
void hw_bias(int direction) { bias=direction; }
void hw_drive_guard(bool enable) { driving=enable; }
bool hw_sources_off(void) { return !bias && !duty && !bad_release; }
static uint8_t pixels[48][3];

uint32_t hw_now(void) { return ms; }
uint32_t hw_trip(void) { return trip; }
void hw_clear(void) { trip=0; }
void hw_off(void) { active=boost=false; load=0; memset(points,0,sizeof points); }
bool hw_off_confirmed(void) { return !active && !boost && !load; }
void hw_abort(uint32_t cause) { hw_drive_off(); trip|=cause; hw_off(); }
void hw_lease(uint32_t at,uint32_t length) { (void)at; (void)length; }
bool hw_matrix(void) { active=!trip; return active; }
bool hw_switch(unsigned k,unsigned x,unsigned y,bool on)
{
    assert(k<7 && x<16 && y<8);
    if (!active || trip) return false;
    points[k][x][y]=on; return true;
}
bool hw_power(RcIntent intent)
{
    uint8_t frame[12];
    assert(!intent.charge && rc_frame(intent,frame));
    boost=intent.boost; load=intent.enable;
    return !trip;
}
void hw_led(unsigned index,uint8_t r,uint8_t g,uint8_t b)
{
    assert(index<48);
    pixels[index][0]=r; pixels[index][1]=g; pixels[index][2]=b;
}
bool hw_send(const uint8_t *p,size_t n)
{
    assert(n && n<=1024 && p[n-1]=='\n');
    memcpy(reply,p,n); reply[n]=0; ++total;
    return true;
}
bool hw_burst(RcCapture *buf,bool logic,unsigned ticks)
{
    assert(ticks>0 && !dma);
    if (logic) memset(buf,255,sizeof *buf);
    else if (duty) {
        for (unsigned i=0;i<256;++i)
            buf->pairs[i]=((i*1000u<256u*duty ? 3320u : 2290u)<<16) | 2290u;
    }
    else for (unsigned i=0;i<256;++i) buf->pairs[i]=0x032a032au;
    dma=1;
    return true;
}
void hw_cancel(void) { dma=0; }
int hw_complete(void) { return dma; }
static RcSample sample(void)
{
    return (RcSample){.vdda=3275,.v5=5240,.vee=-6900,.id=2048,.battery=3682,
        .a=(load&1)?3410:2501,.b=bias<0?170:bias>0?3200:(load&2)?0:2503,.at=ms,.valid=true,.pg=boost,.off=!active};
}
static void step(unsigned n)
{
    while (n--) { ++ms; control_poll(&c,sample()); }
}
static void expect(const char *s)
{
    if (!strstr(reply,s)) { fprintf(stderr,"expected %s got %s\n",s,reply); exit(1); }
    ++checks;
}
static void ask(const char *line,const char *s)
{
    unsigned before=total;
    control_recv(&c,(const uint8_t *)line,strlen(line));
    if (!s) { assert(total==before); return; }
    expect(s); assert(total==before+1);
}
static void init(void)
{
    trip=0;
    control_init(&c,0x1234,JF2_RESET_POR);
    step(10);
    ask("JF2 INFO\n","board=mini-revc");
    ask("JF2 HELLO 2 c0\n","state=ARMED");
    ask("JF2 LEASE 5000\n","OK LEASE");
    assert(c.sup.state==RC_IDLE);
}
static void commit(const char *want)
{
    char cmd[96];
    snprintf(cmd,sizeof cmd,"JF2 TXN COMMIT 1 1 %08x\n",
             (unsigned)jf2_operations_crc(c.jf.txn.ops,c.jf.txn.count));
    ask(cmd,want);
}
static void diagnostic_tests(void)
{
    init();
    ask("JF2 DIAG CAPS\n","next=1");
    ask("JF2 DIAG BIAS 1 4660 1 0\n","ERR");
    ask("JF2 DIAG BIAS 1 4660 0 48\n","ERR");
    c.sensing=true;
    ask("JF2 DIAG BIAS 1 4660 0 4\n","BUSY");
    c.sensing=false;
    assert(!active);
    ask("JF2 DIAG BIAS 1 4660 0 4\n","pending");
    step(5); assert(bias==-1 && driving);
    ask("JF2 DIAG BIAS 1 4660 0 4\n","pending");
    ask("JF2 CAP 100000 0 1\n","BUSY");
    step(15);
    ask("JF2 DIAG GET 1\n","result=ok released=1 n=5");
    expect("v1=170 t1=8"); expect("v3=3200 t3=16");
    ask("JF2 DIAG BIAS 1 4660 0 4\n","result=ok");
    ask("JF2 DIAG BIAS 1 4660 0 5\n","BUSY");
    assert(!bias && !driving && c.job.kind==NONE && !points[6][15][6]);
    ask("JF2 MEAS 1 0\n",NULL); step(32); expect("OK MEAS");
    for (unsigned phase=0;phase<5;phase++) for (unsigned cause=0;cause<5;cause++) {
        init();
        if (cause==2) ask("JF2 LEASE 25\n","OK LEASE");
        if (cause==2) step(24-phase*4);
        ask("JF2 DIAG BIAS 1 4660 0 0\n","pending");
        step(phase*4);
        if (!cause) ask("JF2 DIAG CANCEL 1\n","cancelled released=1");
        if (cause==1) hw_abort(HW_LINK);
        if (cause==3) ms+=9;
        if (cause==4) hw_abort(HW_RESET);
        step(1);
        assert(!bias && !driving && c.job.kind==NONE && !points[6][15][5] && !points[6][15][6]);
        if (cause) assert(!active);
    }
    init();
    ask("JF2 DIAG BIAS 1 4660 0 1\n","pending");
    step(5); bad_release=true; step(4); bad_release=false;
    assert(!active && !bias && !c.diag.released);
    init();
    ask("JF2 DIAG I2C 1 4660 0 0 0 60\n","BUSY");
    ask("JF2 DIAG I2C 1 4660 0 0 1 0\n","BAD_ARG");
    ask("JF2 DIAG PWM 1 4660 0 0 49\n","BAD_ARG");
    led_busy=true;
    ask("JF2 DIAG PWM 1 4660 0 0 500\n","BUSY");
    led_busy=false;
    assert(!active);
    address_result=0;
    ask("JF2 DIAG I2C 1 4660 0 0 1 60\n","pending");
    step(5); ask("JF2 DIAG GET 1\n","nack released=1");
    address_result=1;
    ask("JF2 DIAG I2C 2 4660 0 0 1 60\n","pending");
    step(5); ask("JF2 DIAG GET 2\n","ack released=1");
    ask("JF2 DIAG PWM 3 4660 0 0 500\n","pending");
    step(3); assert(duty==500 && dma);
    ask("JF2 DIAG CANCEL 3\n","cancelled released=1");
    assert(!duty && !dma);
    ask("JF2 DIAG PWM 4 4660 0 1 500\n","pending");
    step(5); ask("JF2 DIAG GET 4\n","ok released=1");
    assert(!duty && !dma && c.diag.minimum==2290 && c.diag.maximum==3320);
    ask("JF2 DIAG PWM 5 4660 0 1 500\n","pending");
    step(3); dma=0; step(4); assert(!active && !duty && !driving);
    init();
    address_result=-1;
    ask("JF2 DIAG I2C 1 4660 0 0 1 60\n","pending");
    step(5); assert(!active && !driving);
    address_result=1;
    trip=0;
}
static void tests(void)
{
    ms=UINT32_MAX-20;
    control_init(&c,0x1234,JF2_RESET_POR);
    ask("JF2 MON\n","state=LOCK");
    step(30020);
    ask("JF2 PWR GET\n","low_idle=1 charge=disabled");
    assert(!boost && !active && c.sup.state==RC_IDLE);
    ms=UINT32_MAX-20;
    init();
    ask("JF2 SELFTEST 0\n","result=pass");
    ask("JF2 PWR GET\n","charge=disabled");
    ask("JF2 LED BATCH 2 20:ff0000 40:0000ff\n","OK LED");
    assert(pixels[23][0]==255 && pixels[24][2]==255);
    ask("JF2 TXN BEGIN 1 0 2\n","OK TXN");
    ask("JF2 TXN ADD 1 0 +2:6:4@1 +5:6:0@1\n","OK TXN");
    commit("OK TXN COMMIT");
    assert(points[2][6][4] && points[5][9][0]);
    ask("JF2 MEAS 20 5\n",NULL); step(37); expect("mv=2501");
    assert(points[2][6][4] && !points[6][6][4]);
    ask("JF2 SCAN 74 20 1 40\n",NULL); step(10); expect("SCAN 74 values=2501:0,2501:1,2501:0");
    ask("JF2 PAIR 0 1\n",NULL); step(31); expect("a=2501 b=2503");
    ask("JF2 CAP 128000 0 1\n","ticks=500"); step(32);
    ask("JF2 READ 0\n","data=2a03");
    ask("JF2 CAP 3200000 0 1 2\n","ticks=20"); step(32);
    ask("JF2 READ 3\n","data=07000700");
    ask("JF2 PWR END\n","OK PWR END"); step(6);
    assert(!active && c.sup.state==RC_IDLE && !c.jf.lease_ms);
    init();
    ask("JF2 MEAS 1 1000\n",NULL); step(20);
    unsigned prev=total;
    control_recv(&c,(const uint8_t *)"JF2 SW ALLOPEN\n",15);
    assert(total==prev+2 && !active && c.job.kind==NONE);
    init();
    ask("JF2 LEASE 25\n","OK LEASE");
    step(10);
    ask("JF2 MON\n","ok=1");
    ask("JF2 MON BAD\n","BAD_ARG");
    ask("JF2 MEAS 1 100\n",NULL); step(15);
    assert(!active && c.jf.faults && !c.pending);
    init();
    ask("JF2 PWR PLAN 00001234 0 000000000001 000000000001 000000000004\n","BAD_ARG");
    ask("JF2 PWR PLAN 00001234 1 000000000001 000000000002 000000000004\n","EPOCH_MISMATCH");
    const char *plan="JF2 PWR PLAN 00001234 0 000000000001 000000000002 000000000004\n";
#ifdef RC_LOAD_TRIAL
    ask(plan,"pending=1"); step(8);
    assert(boost && !load);
    step(4); assert(load==2);
    step(4); assert(load==3);
    step(4); assert(c.sup.state==RC_RUN && c.verified);
    ask("JF2 TXN BEGIN 1 0 1\n","OK TXN");
    ask("JF2 TXN ADD 1 0 +0:15:2@1\n","OK TXN ADD");
    commit("COMMIT_INTERRUPTED"); assert(!boost && !active);
    init(); ask(plan,"pending=1"); step(21);
    RcSample a=sample(); a.shunt=50; control_poll(&c,a);
    assert(!active && !load && !boost);
    init(); ask(plan,"pending=1"); step(21);
    ask("JF2 PWR END\n","OK PWR END"); step(6); assert(!boost && c.sup.state==RC_IDLE);
#else
    ask(plan,"UNSUPPORTED"); assert(!boost && !load);
#endif
    init(); RcSample bad=sample(); bad.id=1010; control_poll(&c,bad);
    assert(c.jf.faults && !active);
    step(25);
    ask("JF2 FAULT CLEAR\n","f=0");
    ask("JF2 MON\n","state=LOCK");
    ask("JF2 HELLO 2 aa\n","state=ARMED");
    ask("JF2 LEASE 5000\n","OK LEASE");
    ask("JF2 SCAN 9 0 0\n","BAD_ARG");
    ask("JF2 CAP 0 1 2\n","BAD_ARG");
    ask("JF2 CAP 100000 0 1 2\n","pending=1"); step(30);
    hw_abort(HW_LINK); step(1);
    assert(!dma && !active && !c.valid_capture && c.jf.faults);
    init();
    ask("JF2 LED BATCH 0\n","OK LED BATCH 0");
    ask("JF2 MON\n","off=1 open=1");
    ask("JF2 TXN QUERY 17\n","result=UNKNOWN");
    ask("JF2 TXN BEGIN 1 0 1\n","OK TXN");
    ask("JF2 TXN ADD 1 0 +0:1:0@1\n","OK TXN ADD");
    commit("OK TXN COMMIT");
    ask("JF2 TXN QUERY 1\n","result=COMMITTED");
    ask("JF2 MON\n","off=0 open=0");
    ask("JF2 SW ALLOPEN\n","OK SW ALLOPEN");
    commit("replayed=1");
    assert(!active && !points[0][1][0]);
    init();
    ask("JF2 PWR END\n","OK PWR END");
    step(10);
    assert(!active && c.sup.state==RC_IDLE);
    init();
    for (unsigned i=0;i<4096;++i) {
        char request[90];
        unsigned j=i%48, x=(i/48)%16, chip=j/8, y=j%8;
        unsigned txid=i+1;
        snprintf(request,sizeof request,"JF2 TXN BEGIN %u %u 1\n",txid,i);
        ask(request,"OK TXN BEGIN");
        bool make=(i/48)%2==0;
        if (!make) --x;
        snprintf(request,sizeof request,"JF2 TXN ADD %u 0 %c%u:%u:%u%s\n",
                 txid,make?'+':'-',chip,x,y,make?"@1":"");
        ask(request,"OK TXN ADD");
        snprintf(request,sizeof request,"JF2 TXN COMMIT %u 1 %08x\n",txid,
                 (unsigned)jf2_operations_crc(c.jf.txn.ops,1));
        ask(request,"OK TXN COMMIT");
        assert(points[chip][rc_x(chip,x)][y]==make);
        step(2);
        if (i%500==0) ask("JF2 PING 1\n","OK PING");
    }
    ask("JF2 PWR END\n","OK PWR END"); step(6);
    assert(!active && c.sup.state==RC_IDLE);
    printf("PASS controller integration: %u response checks\n",checks);
}

static volatile uint32_t sink;
static Jf2Op ops[256];
static char batch[512];
static void run(unsigned kind,unsigned n)
{
    const char *line=kind==0?batch:kind==2?"JF2 SW TAGS\n":"JF2 SW STATUS\n";
    size_t len=strlen(line);
    while (n--) {
        if (kind==1) sink^=jf2_operations_crc(ops,256);
        else {
            control_recv(&c,(const uint8_t *)line,len);
            sink+=reply[4];
        }
    }
}
static void bench(void)
{
    init();
    strcpy(batch,"JF2 LED BATCH 48");
    for (unsigned i=0;i<48;++i) sprintf(batch+strlen(batch)," %u:10ab02",i);
    strcat(batch,"\n");
    ask(batch,"OK LED BATCH 48");
    for (unsigned i=0;i<256;++i)
        ops[i]=(Jf2Op){i%6,i%16,i%8,i%15};
    for (unsigned kind=0;kind<4;++kind) {
        unsigned n=128;
        double values[7];
        for (int k=-1;k<7;++k) {
            clock_t a=clock(); run(kind,n);
            double t=(double)(clock()-a)/CLOCKS_PER_SEC;
            if (t<0.035 && n<1048576) { n*=2; --k; continue; }
            if (k<0) continue;
            double v=t*1e6/n;
            int j=k;
            while (j>0 && values[j-1]>v) {values[j]=values[j-1];--j;}
            values[j]=v;
        }
        printf("%s %.3f us median (7 batches)\n",((const char*[]){"LED48","CRC256","TAGS","STATUS"})[kind],values[3]);
    }
}
static void boot_tests(void)
{
    memset(boot_test_flash,255,sizeof boot_test_flash);
    BootLight v={0};
    assert(!boot_load(&v));
    init();
    ask("JF2 BOOTLED\n","valid=0");
    ask("JF2 BOOTLED 3 255 0 9 0 10\n","BAD_ARG");
    ask("JF2 BOOTLED 1 255 0 0 50 50\n","valid=1 mode=1");
    ask("JF2 PWR END\n","OK PWR END");
    ask("JF2 BOOTLED 3 255 0 0 45 50\n","BUSY");
    control_init(&c,42,JF2_RESET_POR); step(80);
    assert(!active && !boost && !load && c.playing);
    for (unsigned i=0;i<48;++i) assert(pixels[i][0]==128 && !pixels[i][1] && !pixels[i][2]);
    ask("JF2 INFO\n","bootled");
    ask("JF2 MON\n","state=IDLE");
    assert(c.playing);
    ask("JF2 HELLO 2 23\n","ARMED");
    assert(!c.playing);
    for (unsigned i=0;i<48;++i) assert(!pixels[i][0]);
    ask("JF2 LEASE 5000\n","OK LEASE");
    ask("JF2 BOOTLED 3 7 80 222 64 21\n","valid=1 mode=3");
    ask("JF2 PWR END\n","OK PWR END");
    control_init(&c,43,JF2_RESET_SW); step(45);
    assert(!c.playing);
    control_init(&c,44,JF2_RESET_POR); step(6);
    assert(c.playing);
    assert(pixels[rc_led(rc_clip(0,0))][2]>pixels[rc_led(rc_clip(0,12))][2]);
    hw_abort(HW_PIN); step(1);
    assert(!c.playing);
    for (unsigned i=0;i<48;i++) assert(!pixels[i][2]);
    trip=0;
    /* Stop before commit at every halfword, including across both page boundaries. */
    for (unsigned i=0;i<225;++i) {
        BootLight previous;
        assert(boot_load(&previous));
        v=(BootLight){2,i,43,90,44,60};
        boot_test_budget=(int)(i%12);
        assert(boot_save(previous));
        assert(!boot_save(v));
        BootLight recovered;
        assert(boot_load(&recovered) && !memcmp(&previous,&recovered,sizeof previous));
        boot_test_budget=-1;
        assert(boot_save(v) && boot_load(&recovered) && !memcmp(&v,&recovered,sizeof v));
    }
    v.mode=0;
    assert(boot_save(v));
    control_init(&c,45,JF2_RESET_POR); step(100);
    assert(!c.playing && !active);
    memset(boot_test_flash,255,sizeof boot_test_flash);
    fprintf(stderr,"PASS startup persistence, handover, fault and interrupted writes\n");
}
int main(int argc,char **argv)
{
    diagnostic_tests();
    tests();
    boot_tests();
    if (argc>1 && !strcmp(argv[1],"bench")) bench();
    if (argc>1 && !strcmp(argv[1],"serial")) {
        fflush(stdout);
        trip=0;
        control_init(&c,0x1234,JF2_RESET_POR); step(12);
        char line[1024];
        while (fgets(line,sizeof line,stdin)) {
            unsigned prev=total;
            control_recv(&c,(uint8_t *)line,strlen(line));
            for (int i=0;i<1200 && total==prev;++i) step(1);
            if (total!=prev) fputs(reply,stdout);
            fflush(stdout); step(c.job.kind==CAPTURE || c.job.kind==DIAGNOSTIC?40:2);
        }
    }
    return 0;
}
