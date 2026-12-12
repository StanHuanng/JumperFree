#pragma once
#include <stdint.h>
// Scope, ADC stream and logic snapshots run exclusively in console dispatch.
extern uint16_t s_buf[1024];
void capture_timer(uint32_t ticks);
