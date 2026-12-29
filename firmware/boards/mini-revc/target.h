#pragma once
#include "platform.h"
#include "inhibit_f103.h"
#include "stm32f1xx.h"
#define BIT(n) (1u<<(n))
static inline void wait_cycles(uint32_t n)
{
    uint32_t start=DWT->CYCCNT;
    while (DWT->CYCCNT-start<n) {}
}
static inline void delay_us(unsigned us) { wait_cycles(64u*us); }
void led_poll(void);
bool adc_setup(void);
void sample_rails(RcSample *out);
