#pragma once
#include <stdint.h>
#include <stdbool.h>
#include <stddef.h>
#include "supervisor.h"

typedef struct {
    int32_t vdda, v5, vee, battery, shunt, a, b;
    uint32_t id, at;
    bool valid, estop, pg, fault, off;
} RcSample;
typedef union { uint32_t pairs[256]; uint16_t logic[512]; } RcCapture;
enum { HW_LINK=1, HW_STALE=2, HW_DMA=4, HW_PIN=8, HW_TIMER=16, HW_ADC=32, HW_RESET=64 };
uint32_t hw_now(void);
uint32_t hw_trip(void);
void hw_clear(void);
void hw_abort(uint32_t cause);
void hw_off(void);
bool hw_off_confirmed(void);
void hw_lease(uint32_t start, uint32_t ms);
bool hw_matrix(void);
bool hw_switch(unsigned chip,unsigned x,unsigned y,bool on);
bool hw_power(RcIntent intent);
void hw_led(unsigned pixel, uint8_t r,uint8_t g,uint8_t b);
bool hw_send(const uint8_t *bytes,size_t length);
bool hw_burst(RcCapture *buf,bool logic,unsigned ticks);
int hw_complete(void);
void hw_cancel(void);
void hw_bias(int direction);
bool hw_sources_off(void);
void hw_drive_guard(bool enable);
bool hw_pwm_ready(void);
bool hw_pwm(unsigned permille);
bool hw_pwm_finish(void);
void hw_drive_off(void);
int hw_address(unsigned address);
