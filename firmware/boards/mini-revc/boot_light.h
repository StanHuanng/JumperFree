#pragma once
#include <stdint.h>
#include <stdbool.h>
typedef struct { uint8_t mode, r, g, b, brightness, speed; } BootLight;
bool boot_load(BootLight *out);
bool boot_save(BootLight value);
bool boot_valid(BootLight value);
void boot_frame(BootLight value, uint32_t elapsed);
#ifndef STM32F103xB
extern uint16_t boot_test_flash[1024];
extern int boot_test_budget;
#endif
