#ifndef RC_ROUTING_H
#define RC_ROUTING_H
#include "supervisor.h"
#include "jf2_board.h"
#ifndef JF2_MINI_REVC
#error "Rev C routing requires the Rev C protocol profile"
#endif

/* All indices are zero-based. Negative return means out of range. */
int rc_x(unsigned chip, unsigned bus);
int rc_led(unsigned clip);
int rc_clip(unsigned row, unsigned column);
bool rc_admit(const RcSupervisor *s, const uint8_t *map);
bool rc_frame(RcIntent intent, uint8_t frame[12]);
#endif
