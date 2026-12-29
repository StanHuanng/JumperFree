#include "supervisor.h"

#ifdef RC_HOST_SIM
#if defined(__arm__) || defined(__thumb__) || !__STDC_HOSTED__
#error "Simulation only. Do not enable on a board."
#endif
#define SIM_ALLOWED 1
#else
#define SIM_ALLOWED 0
#endif
#ifdef RC_LOAD_TRIAL
#define POWER_ALLOWED 1
#else
#define POWER_ALLOWED SIM_ALLOWED
#endif

enum { LEASE_MS = 5000, PHASE_MS = 100 }; /* simulation deadlines */
bool rc_plan_valid(RcPlan p)
{
    uint64_t power = p.plus | p.ground;
    return (power | p.signals) && !((power | p.signals) >> 48)
        && !(p.plus & p.ground) && !(power & p.signals)
        && (!!p.plus == !!p.ground);
}

void rc_init(RcSupervisor *s)
{
    *s = (RcSupervisor){.state=RC_LOCK, .generation=1, .phase=1};
}

static void enter(RcSupervisor *s, RcState state, uint32_t now)
{
    s->state = state;
    s->since = now;
    ++s->phase;
    s->qualifying = s->needs_charge = false;
}

static bool lock(RcSupervisor *s, RcReason reason, uint32_t now)
{
    if (s->state != RC_LOCK) {
        ++s->generation;
        enter(s, RC_LOCK, now);
    }
    if (s->reason == RC_NONE || s->reason == RC_STOPPED) s->reason = reason;
    s->plan = (RcPlan){0};
    return false;
}

static bool in_range(const RcPolicy *p, RcInputs in)
{
    return p->min_mv && p->min_mv < p->start_mv && p->start_mv < p->stop_mv
        && p->stop_mv < p->max_mv && p->quiet_ms && in.battery_ok
        && in.battery_mv >= p->min_mv && in.battery_mv < p->max_mv;
}

bool rc_step(RcSupervisor *s, const RcPolicy *p, uint32_t now,
             RcInputs in, RcCommand cmd)
{
    if (in.trip || !in.fresh || !in.board_ok || !in.rails_ok)
        return lock(s, RC_UNSAFE, now);
    if (cmd.event == RC_STOP) {
        lock(s, RC_STOPPED, now);
        return true;
    }
    bool matched = cmd.generation == s->generation;
    bool ack = in.ack == s->phase;
    if (s->state == RC_LOCK) {
        if (cmd.event != RC_ARM || !matched || !ack) return false;
        ++s->generation;
        s->reason = RC_NONE;
        enter(s, RC_IDLE, now);
        return true;
    }
    if (s->state == RC_IDLE || s->state == RC_CHARGE) {
        bool valid = in_range(p, in);
        bool ready = valid && in.budget_ok && in.thermal_ok && p->max_charge_ms;
        if (s->state == RC_CHARGE) {
            if (!ready) return lock(s, RC_CHARGE_BAD, now);
            if (now - s->since >= p->max_charge_ms) return lock(s, RC_TIMEOUT, now);
            if (in.busy || cmd.event == RC_WORK || in.battery_mv >= p->stop_mv)
                enter(s, RC_IDLE, now);
        }
        if (cmd.event == RC_WORK) {
            s->qualifying = s->needs_charge = false;
            if (!matched || !rc_plan_valid(cmd.plan)) return false;
            if (cmd.plan.plus && (!POWER_ALLOWED || !in.power_authorized || !in.battery_ok ||
                                  !in.budget_ok || !in.current_ok)) return false;
            ++s->generation;
            s->plan = cmd.plan;
            s->heartbeat = now;
            enter(s, RC_BREAK, now);
            return true;
        }
        if (s->state == RC_IDLE) {
            if (!valid || in.busy || in.ack != s->phase || in.battery_mv > p->start_mv) {
                s->qualifying = s->needs_charge = false;
            } else {
                if (!s->qualifying) s->quiet_since = now;
                s->qualifying = true;
                s->needs_charge = now - s->quiet_since >= p->quiet_ms;
                if (s->needs_charge && ready && SIM_ALLOWED) enter(s, RC_CHARGE, now);
            }
        }
        return cmd.event == RC_TICK;
    }

    /* Neither late heartbeats nor repeated status reads rescue expired work. */
    if (now - s->heartbeat >= LEASE_MS) return lock(s, RC_EXPIRED, now);
    if (s->state != RC_RUN && now - s->since >= PHASE_MS)
        return lock(s, RC_TIMEOUT, now);
    if (s->plan.plus) {
        if (!POWER_ALLOWED || !in.power_authorized || !in.battery_ok || !in.budget_ok || !in.current_ok ||
            (in.fault_valid && in.fault_low)) return lock(s, RC_POWER_BAD, now);
        if ((s->state == RC_GROUND || s->state == RC_VERIFY || s->state == RC_RUN)
            && (!in.pg || !in.fault_valid)) return lock(s, RC_POWER_BAD, now);
        if (s->state == RC_RUN && !in.output_verified)
            return lock(s, RC_POWER_BAD, now);
    }
    /* A normal owner-initiated close needs proof of release. A disconnect,
     * emergency or unconfirmed shutdown must not become an idle charger. */
    if (s->state == RC_DRAIN) {
        if (ack) enter(s, RC_IDLE, now);
        return cmd.event == RC_TICK;
    }
    if (cmd.event == RC_FINISH && matched && s->state == RC_RUN) {
        ++s->generation;
        s->plan = (RcPlan){0};
        enter(s, RC_DRAIN, now);
        return true;
    }
    bool renew = cmd.event == RC_RENEW && matched;
    if (renew) s->heartbeat = now;
    if (ack) {
        switch (s->state) {
        case RC_BREAK: enter(s, s->plan.plus ? RC_START : RC_RUN, now); break;
        case RC_START:
            if (in.pg && in.fault_valid) enter(s, RC_GROUND, now);
            break;
        case RC_GROUND: enter(s, RC_VERIFY, now); break;
        case RC_VERIFY:
            if (!in.output_verified) return lock(s, RC_POWER_BAD, now);
            enter(s, RC_RUN, now);
            break;
        case RC_RUN: break;
        default: return lock(s, RC_UNSAFE, now);
        }
    }
    return renew || cmd.event == RC_TICK;
}

RcIntent rc_intent(const RcSupervisor *s)
{
    RcIntent out = {0};
    out.charge = SIM_ALLOWED && s->state == RC_CHARGE;
    out.signals = s->state == RC_RUN && s->plan.signals != 0;
    if (POWER_ALLOWED && s->plan.plus) {
        out.boost = s->state == RC_START || s->state == RC_GROUND ||
                    s->state == RC_VERIFY || s->state == RC_RUN;
        if (s->state == RC_GROUND || s->state == RC_VERIFY || s->state == RC_RUN) {
            out.select = s->plan.plus;
            out.enable = s->plan.ground;
            if (s->state != RC_GROUND) out.enable |= s->plan.plus;
        }
    }
    return out;
}
