#pragma once
#include <stdint.h>
// Foreground operations only. LED show is synchronous and rebuilds every
// slot from RGB state. LIVE drains USART DMA before returning to dispatch.
typedef union {
  uint8_t pwm[1584];
  uint32_t packet[396]; // two 792-byte continuous frames or one 1560-byte burst
} dma_workspace_t;
extern dma_workspace_t dma_workspace;
