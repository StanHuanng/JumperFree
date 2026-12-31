#include "controller.h"
#include <string.h>

static bool clip_write(unsigned j,unsigned bus,bool on)
{
    return j<48 && hw_switch(j/8,(unsigned)rc_x(j/8,bus),j%8,on);
}

bool probe_on(Controller *c,Probe *p,unsigned j,unsigned y)
{
    if (j>=48 || y<2 || y>6 || hw_trip()) return false;
    unsigned used=0, bus=16;
    for (unsigned b=0;b<16;++b) {
        for (unsigned k=0;k<6;++k) {
            unsigned bits=c->jf.live.bytes[k*16+b];
            if (bits) used|=1u<<b;
            if (k==j/8 && (bits&(1u<<(j%8)))) bus=b;
        }
    }
    for (unsigned i=0;i<c->job.attached;++i) used|=1u<<c->job.probe[i].bus;
    if (p==&c->feedback[1]) used|=1u<<c->feedback[0].bus;
    bool temp=bus==16;
    if (temp) {
        while (bus && (used&(1u<<(bus-1)))) --bus;
        if (!bus) return false;
        --bus;
    }
    if (!hw_switch(6,bus,y,true)) return false;
    if (temp && !clip_write(j,bus,true)) { hw_abort(HW_PIN); return false; }
    *p=(Probe){(uint8_t)j,(uint8_t)bus,(uint8_t)y,temp};
    return true;
}

void probe_off(Probe *p)
{
    if ((p->temp && !clip_write(p->clip,p->bus,false)) || !hw_switch(6,p->bus,p->y,false))
        hw_abort(HW_PIN);
}

static void detach(RcJob *j)
{
    if (j->dma) hw_cancel();
    j->dma=false;
    while (j->attached) {
        --j->attached;
        if (!hw_trip()) probe_off(&j->probe[j->attached]);
    }
}

void sense_cancel(Controller *c)
{
    if (c->job.kind==DIAGNOSTIC) diag_end(c,"cancelled");
    if (c->job.kind) detach(&c->job);
    c->job.kind=NONE;
    if (c->pending) {
        static const uint8_t msg[]="JF2 ERR BUSY measurement interrupted\n";
        if (!hw_send(msg,sizeof msg-1)) hw_abort(HW_LINK);
    }
    c->silent=c->pending=false;
}

static bool attach(Controller *c)
{
    RcJob *j=&c->job;
    static const unsigned digital[]={2,3,6};
    unsigned n=j->kind==SCAN ? 1 : j->count;
    for (unsigned i=0;i<n;++i) {
        if (!probe_on(c,&j->probe[i],j->clips[j->index+i],n==3 ? digital[i] : 4+i)) {
            detach(j);
            return false;
        }
        ++j->attached;
    }
    j->since=hw_now();
    return true;
}

static bool read_page(Controller *c,const Jf2Request *r)
{
    Jf2Device *d=&c->jf;
    uint32_t page;
    if (!c->valid_capture) return jf2_error(d,"BUSY","capture not available");
    if (r->count!=2 || !jf2_uint(d,jf2_token(r,1),&page) || page>=4)
        return jf2_error(d,"BAD_ARG","page 0..3");
    jf2_append(d,"JF2 OK READ %u type=%s ticks=%u vdda=%d crc=%08x data=",
        (unsigned)page,c->logic?"logic":"adc",(unsigned)c->cap_ticks,(int)c->cap_vdda,(unsigned)c->cap_crc);
    const uint8_t *p=(const uint8_t *)&c->capture+256*page;
    static const char h[]="0123456789abcdef";
    for (unsigned i=0;i<256;++i) {
        d->tx[d->tx_len++]=h[p[i]>>4];
        d->tx[d->tx_len++]=h[p[i]&15];
    }
    return true;
}

bool sense_request(Controller *c,const Jf2Request *r)
{
    Jf2Device *d=&c->jf;
    const char *cmd=r->body;
    if (!strcmp(cmd,"READ")) return read_page(c,r);
    if (c->sensing) return jf2_error(d,"BUSY","power verification owns probes");
    RcJob work={0};
    unsigned first=1;
    uint32_t rate=0;
    if (!strcmp(cmd,"MEAS")) {
        work.kind=MEASURE; work.count=1;
        if (r->count!=3 || !jf2_uint(d,jf2_token(r,2),&work.window) || work.window>1000)
            return jf2_error(d,"BAD_ARG","expected clip and 0..1000 ms");
    } else if (!strcmp(cmd,"PAIR")) {
        work.kind=PAIR; work.count=2;
        if (r->count!=3) return jf2_error(d,"BAD_ARG","two clips");
    } else if (!strcmp(cmd,"SCAN")) {
        work.kind=SCAN; first=2;
        if (r->count<3 || r->count>50 || !jf2_uint(d,jf2_token(r,1),&work.nonce))
            return jf2_error(d,"BAD_ARG","SCAN nonce clips");
        work.count=(uint8_t)(r->count-2);
    } else {
        work.kind=CAPTURE; first=2;
        if ((r->count!=4 && r->count!=5) || !jf2_uint(d,jf2_token(r,1),&rate))
            return jf2_error(d,"BAD_ARG","CAP rate a b [c]");
        bool logic=r->count==5;
        if (rate<(logic?100000u:64000u) || rate>(logic?3200000u:320000u))
            return jf2_error(d,"BAD_ARG","rate out of range");
        work.count=logic?3:2;
        work.ticks=(64000000u+rate-1)/rate;
    }
    uint64_t seen=0;
    for (unsigned i=0;i<work.count;++i) {
        uint32_t j;
        if (!jf2_uint(d,jf2_token(r,first+i),&j) || j>=48 || (seen&(UINT64_C(1)<<j)))
            return jf2_error(d,"BAD_ARG","distinct clips 0..47");
        seen|=UINT64_C(1)<<j;
        work.clips[i]=(uint8_t)j;
    }
    if (!signal_ready(c) || (seen&~c->sup.plan.signals)) return jf2_error(d,"BUSY","signals unavailable");
    c->job=work;
    if (!attach(c)) { c->job.kind=NONE; return jf2_error(d,"BUSY","no free BUS"); }
    if (work.kind==CAPTURE) {
        c->valid_capture=false;
        jf2_append(d,"JF2 OK CAP pending=1 ticks=%u",(unsigned)work.ticks);
    } else c->pending=c->silent=true; /* emit one standard response on completion */
    return true;
}

void sense_poll(Controller *c)
{
    RcJob *j=&c->job;
    Jf2Device *d=&c->jf;
    uint32_t dt=hw_now()-j->since;
    unsigned settle=j->kind==SCAN ? 3u : 30u;
    if (!j->dma && (dt<settle || c->sample.at-j->since>dt || c->sample.at-j->since<settle)) return;
    if (j->kind==CAPTURE) {
        if (!j->dma) {
            c->logic=j->count==3;
            c->cap_vdda=c->sample.vdda; c->cap_ticks=j->ticks;
            if (!hw_burst(&c->capture,c->logic,j->ticks)) { hw_abort(HW_DMA); return; }
            j->dma=true; j->since=hw_now();
            return;
        }
        int done=hw_complete();
        if (!done && dt<10) return;
        detach(j);
        j->kind=NONE;
        if (done!=1 || hw_trip()) { hw_abort(HW_DMA); return; }
        /* Do not expose unrelated GPIO bits to the host. */
        if (c->logic) for (unsigned i=0;i<512;++i) c->capture.logic[i]=(c->capture.logic[i]>>6)&7;
        c->cap_crc=jf2_crc32(&c->capture,sizeof c->capture,0);
        c->valid_capture=true;
        return;
    }
    int v=c->sample.a;
    Probe p=j->probe[0];
    if (j->kind==MEASURE) {
        if (!j->samples || v<j->minimum) j->minimum=v;
        if (!j->samples || v>j->maximum) j->maximum=v;
        ++j->samples;
        j->sum+=v;
        if (dt<settle+j->window && j->samples<1001) return;
    }
    detach(j);
    if (hw_trip()) { sense_cancel(c); return; }
    d->tx_len=0;
    if (j->kind==MEASURE) {
        jf2_append(d,"JF2 OK MEAS %u mv=%d min=%d max=%d n=%u bus=%u temp=%u",
            p.clip,(int)(j->sum/j->samples),(int)j->minimum,(int)j->maximum,j->samples,p.bus,p.temp);
    } else if (j->kind==PAIR) {
        jf2_append(d,"JF2 OK PAIR %u %u a=%d b=%d",j->clips[0],j->clips[1],v,(int)c->sample.b);
    } else {
        j->values[j->index]=v;
        if (p.temp) j->temporary[j->index/32]|=1u<<(j->index%32);
        if (++j->index<j->count) {
            if (!attach(c)) sense_cancel(c);
            return;
        }
        jf2_append(d,"JF2 OK SCAN %u values=",(unsigned)j->nonce);
        for (unsigned i=0;i<j->count;++i)
            jf2_append(d,"%s%d:%u",i?",":"",(int)j->values[i],(unsigned)((j->temporary[i/32]>>(i%32))&1));
    }
    jf2_append(d,"\n");
    j->kind=NONE;
    c->pending=false;
    if (!hw_send((uint8_t *)d->tx,d->tx_len)) hw_abort(HW_LINK);
}
