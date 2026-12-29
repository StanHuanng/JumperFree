#include "routing.h"
#include "revc_mapping.h"
#include <string.h>

int rc_x(unsigned chip, unsigned bus)
{
    return chip < JF2_SVC_CHIP && bus < 16 ? jf_revc_x[chip][bus] : -1;
}
int rc_led(unsigned clip)
{
    return clip < 48 ? jf_revc_led[clip] : -1;
}
int rc_clip(unsigned row, unsigned column)
{
    /* Physical view from the Clip side, USB up. A=0, B=1. */
    static const uint8_t order[48] = {
        20,21,22,23,19,18,17,16,12,13,14,15,11,10,9,8,4,5,6,7,3,2,1,0,
        40,41,42,43,47,46,45,44,32,33,34,35,39,38,37,36,24,25,26,27,31,30,29,28
    };
    return row < 2 && column < 24 ? order[24*row+column] : -1;
}

/* Validate a complete logical target, never just the most recent ADD frame. */
bool rc_admit(const RcSupervisor *s, const uint8_t *map)
{
    if (!map || !rc_intent(s).signals || !rc_plan_valid(s->plan)) return false;
    for (unsigned chip=0; chip<JF2_CHIPS; ++chip) {
        unsigned used=0;
        for (unsigned bus=0; bus<16; ++bus) {
            unsigned bits=map[chip*JF2_MAP_BYTES+bus];
            if (bits & used) return false;
            used |= bits;
        }
        if (chip==JF2_SVC_CHIP && used) return false;
        if (used & ~(unsigned)(s->plan.signals >> (chip*8))) return false;
    }
    return true;
}

static void set_bit(uint8_t *frame, unsigned index)
{
    frame[index/8] |= (uint8_t)(1u << (index%8));
}

/* LSB first in every byte. Never reuse the shift register after CH traffic. */
bool rc_frame(RcIntent intent, uint8_t frame[12])
{
    memset(frame,0,12);
    if ((intent.select | intent.enable) >> 48) return false;
    if (!intent.boost && (intent.select || intent.enable)) return false;
    if (intent.charge && (intent.boost || intent.signals)) return false;
    if (intent.enable && !(intent.enable & ~intent.select)) return false;
    for (unsigned j=0; j<48; ++j) {
        if (intent.select & (UINT64_C(1)<<j)) set_bit(frame,jf_revc_sel_tx[j]);
        if (intent.enable & (UINT64_C(1)<<j)) set_bit(frame,jf_revc_en_tx[j]);
    }
    return true;
}
