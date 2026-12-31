#pragma once
#include "jf2.h"
#include "platform.h"
#include "boot_light.h"
#include "routing.h"

typedef struct { uint8_t clip, bus, y; bool temp; } Probe;
typedef enum { NONE, MEASURE, PAIR, SCAN, CAPTURE, DIAGNOSTIC } JobKind;
typedef enum { WEAK, ADDRESS, PULSE } RcAction;
typedef struct {
    uint32_t id, epoch, started, last, at[5];
    RcAction action;
    unsigned second, value;
    uint32_t sum;
    int vdda;
    unsigned minimum, maximum;
    int mv[5];
    const char *result;
    uint8_t clip, stage;
    bool bridge, released;
} RcDiagnostic;
typedef struct {
    JobKind kind;
    uint8_t clips[48], count,index,attached;
    Probe probe[3];
    uint32_t since, window, ticks, nonce;
    int32_t minimum,maximum,sum,values[48];
    uint32_t temporary[2];
    uint16_t samples;
    bool dma;
} RcJob;
typedef struct {
    Jf2Device jf;
    RcSupervisor sup;
    RcSample sample;
    RcJob job;
    RcDiagnostic diag;
    RcCapture capture;
    Probe feedback[2];
    uint32_t last, high, ack, fault, phase_at, cap_ticks, cap_crc;
    uint32_t reset_flags, early_pc, worst_gap, previous_at;
    BootLight startup;
    uint32_t light_start, light_tick;
    bool playing;
    bool sampled;
    int32_t cap_vdda;
    bool sensing, pending, silent, verified, closing, valid_capture, logic, cold;
} Controller;
void control_init(Controller *c,uint32_t boot,Jf2ResetCause cause);
void control_poll(Controller *c,RcSample sample);
void control_recv(Controller *c,const uint8_t *data,size_t size);
bool sense_request(Controller *c,const Jf2Request *r);
bool probe_on(Controller *c,Probe *p,unsigned clip,unsigned y);
void probe_off(Probe *p);
void sense_poll(Controller *c);
void sense_cancel(Controller *c);
bool signal_ready(Controller *c);
bool diag_request(Controller *c,const Jf2Request *r);
void diag_poll(Controller *c);
void diag_end(Controller *c,const char *result);
