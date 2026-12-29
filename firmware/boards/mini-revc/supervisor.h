#ifndef RC_SUPERVISOR_H
#define RC_SUPERVISOR_H
#include <stdbool.h>
#include <stdint.h>

/* Pure decision model. No pin writes. All times are monotonic ms.
 * One owner must call rc_step regularly, including during UART silence.
 * Only the host simulator can exercise supply and charge sequences. */
typedef enum {
    RC_LOCK, RC_IDLE, RC_CHARGE, RC_BREAK, RC_START, RC_GROUND,
    RC_VERIFY, RC_RUN, RC_DRAIN
} RcState;
typedef enum {
    RC_NONE, RC_STOPPED, RC_UNSAFE, RC_EXPIRED, RC_POWER_BAD,
    RC_TIMEOUT, RC_CHARGE_BAD
} RcReason;
typedef enum { RC_TICK, RC_ARM, RC_STOP, RC_WORK, RC_RENEW, RC_FINISH } RcEvent;
typedef struct {
    uint64_t plus, ground, signals; /* bit 0 = J1, never screen position */
} RcPlan;
typedef struct {
    RcEvent event;
    uint32_t generation;
    RcPlan plan;
} RcCommand;
typedef struct {
    bool board_ok, rails_ok, trip, fresh; /* includes latched ISR/reset cause */
    bool battery_ok, budget_ok, thermal_ok, current_ok;
    bool power_authorized; /* exact plan, external supply excluded, validated limits */
    bool pg, fault_valid, fault_low, output_verified;
    bool busy; /* guide, staging, live measurement or external session */
    uint16_t battery_mv;
    uint32_t ack; /* current phase completed, including physical settling */
} RcInputs;
typedef struct {
    uint16_t min_mv, start_mv, stop_mv, max_mv;
    uint32_t quiet_ms, max_charge_ms;
} RcPolicy;
typedef struct {
    RcState state;
    RcReason reason;
    uint32_t generation, phase, since, heartbeat, quiet_since;
    bool qualifying, needs_charge;
    RcPlan plan;
} RcSupervisor;
typedef struct {
    bool charge, boost, signals;
    uint64_t select, enable; /* only enable after full frame and inhibit check */
} RcIntent;

void rc_init(RcSupervisor *s);
bool rc_plan_valid(RcPlan p);
/* false = rejected command or interlock. Always consume the resulting intent. */
bool rc_step(RcSupervisor *s, const RcPolicy *policy, uint32_t now,
             RcInputs in, RcCommand cmd);
RcIntent rc_intent(const RcSupervisor *s);
#endif
