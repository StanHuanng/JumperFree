#pragma once
#include <stdint.h>
#include <stdbool.h>

void live_run(uint32_t a,uint32_t b,uint32_t baud,uint32_t rate,uint32_t frames,bool loop,bool panel);
void panel_write(const char *text,bool init);
void logic_dma(uint32_t a,uint32_t b,uint32_t c,uint32_t rate,bool packed);
void la3_run(uint32_t a,uint32_t b,uint32_t c);
void revb_i2c(uint32_t scl, uint32_t sda, bool oled);
bool panel_rails(void);
