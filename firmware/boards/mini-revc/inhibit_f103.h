#ifndef RC_INHIBIT_F103_H
#define RC_INHIBIT_F103_H
#include <stdint.h>
typedef struct {
    uint32_t reset_flags;
    uint32_t early_pc; /* PC13 is the SW1 memory RC, not a debounced button */
    uint32_t backup_domain;
} RcBootSample;

/* First peripheral setup after reset, before starting clocks or the console. */
RcBootSample rc_boot_inhibited(void);
/* Inhibit-only ISR primitive. No UART, shift clocks, latch edges or waits. */
void rc_cut_outputs(void);
/* Foreground cleanup after stopping DMA and revoking pending bus writes. */
void rc_release_probes(void);
#endif
