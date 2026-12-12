/**
  * file  : jf2_link.c
  * brief : JF2 core bound to the JumperFree mini hardware.
  *           crosspoint (chip 0..6, x, y) -> ch_write(chip + 1, x, y)
  *           chip 6 y 6 (TEST_SRC)        -> PB8 high while any is closed
  *           all_open                     -> CH_RST pulse, PB8 low
  *           LED clip n (FLIP n)          -> RGB at the clip's panel position
  *           +5V / -7V out of range       -> HW_FAULT (all open, SAFE),
  *                                           matrix held in reset
  *           MEAS clip                    -> clip's BUS (or a free BUS with a
  *                                           temporary clip switch) -> U307 Y4
  *                                           -> MEAS_A -> PA0, then restored
  */
#include <string.h>
#include "adc.h"
#include "board.h"
#include "ch446q.h"
#include "clipmap.h"
#include "jf2.h"
#include "jf2_link.h"
#include "fast_link.h"
#include "scope.h"
#include "ws2812.h"

#define SUPPLY_CHECK_MS  500U
#define MEAS_SETTLE_MS   30U     /* 1 MOhm input against a few nF of BUS */
#define SURVEY_SETTLE_MS 2U      /* coarse localization only; use MEAS for final checks */
#define MEAS_MAX_N       65535U

static Jf2Device s_dev;

uint32_t *jf2_capture_parity(void)
{
  return s_dev.parity;
}
static bool s_led_dirty;
static bool s_supply_bad;
static uint32_t s_last_check;
static uint32_t s_tick_last;
static uint64_t s_tick_high;

/* PB8 TEST_DRV feeds U307 Y6 (TEST_SRC) through R409 1.5k: high while any
 * U307 Y6 switch is closed, so a net on TEST_SRC sees a weak 3.3 V */
static void test_drive(bool high)
{
  GPIOB->BSRR = high ? (1UL << 8) : (1UL << 24);
}

static bool test_src_used(void)
{
  for (uint32_t x = 0U; x < CH_X; x++)
  {
    if (ch_get(CH_SVC, x, SVC_Y_TEST))
    {
      return true;
    }
  }
  return false;
}

static void hw_set_crosspoint(void *ctx, uint8_t chip, uint8_t x, uint8_t y, bool on)
{
  (void)ctx;
  if (chip < JF2_CHIPS)
  {
    if (!ch_enabled() && !s_supply_bad)
    {
      ch_enable();  /* e.g. after console 'mx off'; the core only commits when ARMED */
    }
    ch_write(chip + 1U, x, y, on);
    if ((chip == JF2_SVC_CHIP) && (y == JF2_SVC_Y_TEST))
    {
      test_drive(test_src_used());
    }
  }
}

static void hw_all_open(void *ctx)
{
  (void)ctx;
  ch_clear();
  test_drive(false);
}

static void hw_set_led(void *ctx, uint8_t clip, uint8_t r, uint8_t g, uint8_t b)
{
  (void)ctx;
  if (clip < JF2_CLIPS)
  {
    ws2812_set(CLIPMAP[clip].led - 1U, r, g, b);
    s_led_dirty = true;
  }
}

/* MEAS_A front end: Vadc = 0.2516 x Vbus + 0.5592 x VDDA, so the input range
 * is about -7.4..+5.5 V. An open input reads about 2.5 V. */
static int32_t bus_mv(uint32_t raw, int32_t vdda)
{
  int32_t vadc = ((int32_t)raw * vdda + 2047) / 4095;
  return (vadc * 10000 - 5592 * vdda) / 2516;
}

static bool hw_measure(void *ctx, uint8_t clip, uint16_t window_ms, Jf2Meas *m)
{
  (void)ctx;
  probe_ch_t p = { clip, 0U, false };
  if (!ch_enabled() && !s_supply_bad)
  {
    ch_enable();
  }
  if (!scope_attach_clip(&p, SVC_Y_MEAS_A))
  {
    return false;
  }
  uint32_t attached = board_millis();
  int32_t vdda = adc_vdda_mv(adc_read(17U,32U));
  while (board_millis()-attached <= MEAS_SETTLE_MS) {}
  if (!vdda || board_estop_pin()) {scope_detach(&p,SVC_Y_MEAS_A);return false;}
  uint32_t lo = 4095U, hi = 0U, sum = 0U, n = 0U;
  uint32_t t0 = board_millis();
  do
  {
    uint32_t v = adc_read(0U, (window_ms == 0U) ? 16U : 4U);
    lo = (v < lo) ? v : lo;
    hi = (v > hi) ? v : hi;
    sum += v;
    n++;
  } while (((board_millis() - t0) < window_ms) && (n < MEAS_MAX_N));
  scope_detach(&p, SVC_Y_MEAS_A);
  m->mv = bus_mv((sum + n / 2U) / n, vdda);
  m->min_mv = bus_mv(lo, vdda);
  m->max_mv = bus_mv(hi, vdda);
  m->samples = (uint16_t)n;
  m->bus = (uint8_t)p.bus;
  m->temp = p.temp;
  return true;
}

/* Both paths settle concurrently. ADC1 reads the two buffered outputs
 * consecutively at long sample time, not a synchronous waveform capture. */
static bool hw_pair(void *ctx,uint8_t left,uint8_t right,int32_t *va,int32_t *vb)
{
  (void)ctx;
  if (!ch_enabled() || s_supply_bad || board_estop_pin() || ch_count_on()) return false;
  probe_ch_t a={.flip=left}, b={.flip=right};
  if (!scope_attach_clip(&a,4)) return false;
  if (!scope_attach_clip(&b,5)) {scope_detach(&a,4); return false;}
  uint32_t attached=board_millis();
  int32_t vdda=adc_vdda_mv(adc_read(17U,32U));
  while (board_millis()-attached <= MEAS_SETTLE_MS && !board_estop_pin()) {}
  bool ok=vdda>0 && !board_estop_pin();
  if (ok) {
    *va=bus_mv(adc_read(0U,16U),vdda);
    *vb=bus_mv(adc_read(5U,16U),vdda);
  }
  scope_detach(&b,5);
  scope_detach(&a,4);
  return ok;
}

static bool hw_survey(void *ctx, uint8_t clip, Jf2Meas *m)
{
  (void)ctx;
  probe_ch_t p = { clip, 0U, false };
  if (!ch_enabled() && !s_supply_bad)
  {
    ch_enable();
  }
  if (!scope_attach(&p, SVC_Y_MEAS_A))
  {
    return false;
  }
  int32_t vdda = adc_vdda_mv(adc_read(17U, 16U));
  board_delay_ms(SURVEY_SETTLE_MS);
  uint16_t raw = adc_read(0U, 16U);
  scope_detach(&p, SVC_Y_MEAS_A);
  m->mv = bus_mv(raw, vdda);
  m->temp = p.temp;
  return vdda > 0;
}

/* board_millis wraps after ~49 days; the core needs a monotonic 64-bit clock */
static uint64_t hw_now_ms(void *ctx)
{
  (void)ctx;
  uint32_t now = board_millis();
  if (now < s_tick_last)
  {
    s_tick_high += (uint64_t)1U << 32;
  }
  s_tick_last = now;
  return s_tick_high | now;
}

/* The core's buffer is valid only during this call */
static void emit(void *ctx, const uint8_t *line, size_t len)
{
  (void)ctx;
  fast_reply(line, len);
}

/* Not a true per-boot nonce: device UID folded with SysTick and uptime */
static uint32_t boot_id(void)
{
  const volatile uint32_t *uid = (const volatile uint32_t *)UID_BASE;
  return uid[0] ^ uid[1] ^ uid[2] ^ SysTick->VAL ^ (board_millis() * 2654435761U);
}

static bool supplies_ok(void)
{
  adc_report_t r;
  adc_measure(&r);
  return (r.v5_mv >= 4600) && (r.v5_mv <= 5300) && (r.vee_mv >= -7500) && (r.vee_mv <= -6500);
}

static void check_supplies(void)
{
  bool bad = !supplies_ok();
  if (bad && !s_supply_bad)
  {
    jf2_fault_hw(&s_dev, true);  /* all open, SAFE, f=4 latched */
    ch_disable();
  }
  else if (!bad && s_supply_bad)
  {
    jf2_fault_hw(&s_dev, false);  /* source gone; FAULT CLEAR + HELLO re-arm */
    ch_enable();
  }
  s_supply_bad = bad;
}

void jf2_link_init(void)
{
  static const Jf2Hw hw = { NULL, hw_set_crosspoint, hw_all_open, hw_set_led, hw_now_ms, hw_measure, hw_survey, hw_pair };
  (void)jf2_init(&s_dev, &hw, emit, NULL, boot_id(),
                 ((board_boot()->reset_flags & RCC_CSR_SFTRSTF) != 0U) ? JF2_RESET_SW : JF2_RESET_POR);
  s_supply_bad = false;
  check_supplies();
  if (!s_supply_bad)
  {
    ch_enable();
  }
  s_last_check = board_millis();
}

void jf2_link_line(char *line, size_t len)
{
  /* Foreground owns LINE_MAX. The core consumes the line synchronously. */
  if (len < JF2_FRAME_MAX) line[len++]='\n';
  else len=JF2_FRAME_MAX-1U; /* missing LF => BAD_FRAME */
  jf2_process_request(&s_dev,(const uint8_t *)line,len);
}

void jf2_link_poll(void)
{
  jf2_poll(&s_dev);
  if ((board_millis() - s_last_check) >= SUPPLY_CHECK_MS)
  {
    s_last_check = board_millis();
    check_supplies();
  }
  if (s_led_dirty)
  {
    s_led_dirty = false;
    ws2812_show();
  }
}

bool jf2_link_release(void)
{
  if (!s_dev.hello && (s_dev.epoch == 0U))
  {
    return false;  /* JF2 never touched the matrix since the last release */
  }
  jf2_reboot(&s_dev, boot_id(), JF2_RESET_SW);
  return true;
}
