#include "controller.h"
#include "target.h"
#include <errno.h>

/* Keep newlib allocation inside the reserved heap, including error paths. */
void *_sbrk(ptrdiff_t delta)
{
    extern uint8_t _heap_base, _heap_limit;
    static uintptr_t cur;
    if (!cur) cur=(uintptr_t)&_heap_base;
    if (delta<0 || (uintptr_t)delta>(uintptr_t)&_heap_limit-cur) {
        errno=ENOMEM;
        return (void *)-1;
    }
    uintptr_t old=cur;
    cur+=(uintptr_t)delta;
    return (void *)old;
}

static Controller app;
static volatile uint32_t now, reason, lease_at, lease_ms, last_sample;
static volatile bool enabled, watching;
static volatile bool drive_watch;
static volatile uint32_t drive_since;

void hw_drive_guard(bool enable)
{
    drive_since=now;
    drive_watch=enable;
}
#ifdef RC_LOAD_TRIAL
static volatile uint32_t boost_at;
#endif
enum { RX=512, TX=2048 };
static uint8_t rx[RX], tx[TX];
static volatile uint32_t put, take, head, tail;
static volatile bool resync;

uint32_t hw_now(void) { return now; }
uint32_t hw_trip(void) { return reason; }
void hw_clear(void)
{
    __disable_irq();
    if (!enabled && (GPIOC->IDR&BIT(13)) && !(GPIOC->IDR&BIT(14)) && !resync)
        reason=0;
    __enable_irq();
}
void hw_abort(uint32_t source)
{
    hw_drive_off();
    rc_release_probes();
    rc_cut_outputs();
    enabled=false;
    reason|=source;
}

void hw_lease(uint32_t at,uint32_t ms)
{
    __disable_irq();
    lease_at=at; lease_ms=ms;
    __enable_irq();
}

void SysTick_Handler(void)
{
    ++now;
    if (!watching) return;
    if (drive_watch && now-drive_since>=8) hw_abort(HW_TIMER);
    if (!(GPIOC->IDR&BIT(13))) hw_abort(HW_PIN);
    if (now-last_sample>=15) hw_abort(HW_STALE);
    if (enabled && (!lease_ms || now-lease_at>=lease_ms)) hw_abort(HW_TIMER);
#ifdef RC_LOAD_TRIAL
    if ((GPIOA->ODR&BIT(12)) && (now-boost_at>=30000 ||
        (now-boost_at>=4 && (GPIOC->IDR&(BIT(14)|BIT(15)))!=(BIT(14)|BIT(15)))))
        hw_abort(HW_PIN);
#endif
}

void EXTI15_10_IRQHandler(void)
{
    uint32_t edges=EXTI->PR&(BIT(13)|BIT(14)|BIT(15));
    EXTI->PR=edges;
    if ((edges&BIT(13)) || ((GPIOA->ODR&BIT(12)) && (edges&(BIT(14)|BIT(15)))))
        hw_abort(HW_PIN);
}

static void fatal(void) __attribute__((noreturn));
static void fatal(void)
{
    __disable_irq();
    rc_release_probes();
    rc_cut_outputs();
    for (;;) {} /* watchdog */
}
void HardFault_Handler(void) { fatal(); }
void NMI_Handler(void) { fatal(); }
void MemManage_Handler(void) { fatal(); }
void BusFault_Handler(void) { fatal(); }
void UsageFault_Handler(void) { fatal(); }

void USART1_IRQHandler(void)
{
    uint32_t sr=USART1->SR;
    if (sr&(USART_SR_RXNE|USART_SR_ORE|USART_SR_FE|USART_SR_NE|USART_SR_PE)) {
        uint8_t b=(uint8_t)USART1->DR;
        if ((sr&(USART_SR_ORE|USART_SR_FE|USART_SR_NE|USART_SR_PE)) || put-take>=RX) {
            hw_abort(HW_LINK); resync=true;
        } else if (resync) {
            if (b=='\n') resync=false;
        } else {
            rx[put&(RX-1)]=b; __DMB(); ++put;
        }
    }
    if ((sr&USART_SR_TXE) && (USART1->CR1&USART_CR1_TXEIE)) {
        if (head!=tail) { USART1->DR=tx[tail&(TX-1)]; ++tail; }
        else USART1->CR1&=~USART_CR1_TXEIE;
    }
}

bool hw_send(const uint8_t *p,size_t n)
{
    uint32_t w=head;
    if (n>TX-(w-tail)) return false;
    for (size_t i=0;i<n;++i) tx[(w+i)&(TX-1)]=p[i];
    __DMB();
    head=w+n;
    USART1->CR1|=USART_CR1_TXEIE;
    return true;
}

static bool authorized(void)
{
    return !reason && lease_ms && now-lease_at<lease_ms && now-last_sample<15 &&
           (GPIOC->IDR&BIT(13));
}

static void shift(uint32_t bits,unsigned n,unsigned delay)
{
    for (unsigned i=0;i<n;++i) {
        GPIOB->BSRR=(bits&1)?BIT(15):BIT(31);
        wait_cycles(delay); GPIOB->BSRR=BIT(13);
        wait_cycles(delay); GPIOB->BSRR=BIT(29);
        wait_cycles(delay); bits>>=1;
    }
}

static void latch(const uint8_t frame[12])
{
    GPIOB->BSRR=BIT(5);
    delay_us(50);
    for (unsigned i=0;i<12;++i) shift(frame[i],8,128);
    GPIOB->BSRR=BIT(31)|BIT(20);
    delay_us(5);
    GPIOB->BSRR=BIT(4);
    delay_us(50);
}

void hw_off(void)
{
    rc_cut_outputs();
    enabled=false;
    hw_cancel();
    rc_release_probes();
    latch((const uint8_t[12]){0});
}

bool hw_matrix(void)
{
    if (!authorized()) return false;
    delay_us(20);
    __disable_irq();
    if (authorized()) { enabled=true; GPIOA->BSRR=BIT(24); }
    __enable_irq();
    delay_us(5);
    return enabled && authorized();
}

bool hw_switch(unsigned chip,unsigned x,unsigned y,bool on)
{
    static const uint8_t stb[]={12,14,10,11,1,0,7};
    if (!enabled || chip>=7 || x>=16 || y>=8 || !authorized()) return false;
    shift(__RBIT((y<<4)|x)>>25,7,32);
    GPIOB->BSRR=on?BIT(15):BIT(31);
    wait_cycles(32);
    GPIO_TypeDef *port=chip==6?GPIOA:GPIOB;
    uint32_t pin=BIT(stb[chip]);
    __disable_irq();
    bool ok=enabled && authorized();
    if (ok) {
        port->BSRR=pin; wait_cycles(32); port->BSRR=pin<<16;
    }
    __enable_irq();
    wait_cycles(32);
    GPIOB->BSRR=BIT(31);
    return ok && !reason;
}

bool hw_power(RcIntent intent)
{
#ifdef RC_LOAD_TRIAL
    uint8_t frame[12];
    if (!enabled || !authorized() || !intent.boost || intent.charge || !rc_frame(intent,frame))
        return false;
    if (intent.enable) latch(frame);
    __disable_irq();
    bool ok=enabled && authorized() && !(GPIOA->IDR&BIT(11));
    if (intent.enable) {
        ok=ok && (GPIOA->IDR&BIT(12)) &&
           (GPIOC->IDR&(BIT(14)|BIT(15)))==(BIT(14)|BIT(15));
        if (ok) GPIOB->BSRR=BIT(21);
    } else if (ok) {
        boost_at=now;
        GPIOA->BSRR=BIT(12);
    }
    __enable_irq();
    return ok && !reason;
#else
    (void)intent;
    return false;
#endif
}

static void clocks(void)
{
    RCC->CR|=RCC_CR_HSEON;
    for (unsigned i=0;!(RCC->CR&RCC_CR_HSERDY);++i) if (i>=400000) fatal();
    FLASH->ACR=FLASH_ACR_PRFTBE|FLASH_ACR_LATENCY_2;
    RCC->CFGR=RCC_CFGR_PLLSRC|RCC_CFGR_PLLMULL8|RCC_CFGR_PPRE1_DIV2|RCC_CFGR_ADCPRE_DIV6;
    RCC->CR|=RCC_CR_PLLON|RCC_CR_CSSON;
    while (!(RCC->CR&RCC_CR_PLLRDY)) {}
    RCC->CFGR|=RCC_CFGR_SW_PLL;
    while ((RCC->CFGR&RCC_CFGR_SWS)!=RCC_CFGR_SWS_PLL) {}
    SystemCoreClock=64000000;
    CoreDebug->DEMCR|=CoreDebug_DEMCR_TRCENA_Msk;
    DWT->CTRL|=DWT_CTRL_CYCCNTENA_Msk;
    if (SysTick_Config(64000)) fatal();
    NVIC_SetPriority(SysTick_IRQn,1);
}

static void interface_setup(void)
{
    RCC->APB2ENR|=RCC_APB2ENR_USART1EN;
    GPIOA->BSRR=BIT(10);
    GPIOA->CRH=(GPIOA->CRH&~0xff0u)|0x890u;
    USART1->BRR=556;
    USART1->CR1=USART_CR1_RE|USART_CR1_TE|USART_CR1_RXNEIE|USART_CR1_UE;
    NVIC_SetPriority(USART1_IRQn,3);
    NVIC_EnableIRQ(USART1_IRQn);
    AFIO->EXTICR[3]=(AFIO->EXTICR[3]&15u)|0x2220u;
    uint32_t mask=BIT(13)|BIT(14)|BIT(15);
    EXTI->FTSR|=mask; EXTI->PR=mask; EXTI->IMR|=mask;
    NVIC_SetPriority(EXTI15_10_IRQn,0);
    NVIC_EnableIRQ(EXTI15_10_IRQn);
}

int main(void)
{
    RcBootSample boot=rc_boot_inhibited();
    RCC->CSR|=RCC_CSR_RMVF;
    IWDG->KR=0x5555; IWDG->PR=3; IWDG->RLR=500;
    IWDG->KR=0xaaaa; IWDG->KR=0xcccc;
    clocks();
    if (boot.backup_domain&(RCC_BDCR_LSEON|RCC_BDCR_RTCEN)) fatal();
    if (!adc_setup()) fatal();
    bool cold=(boot.reset_flags&RCC_CSR_PORRSTF)!=0;
    bool dog=(boot.reset_flags&(RCC_CSR_IWDGRSTF|RCC_CSR_WWDGRSTF))!=0;
    /* SW1 memory capacitor also starts discharged at POR. Wait only on a
     * clean power-on, inhibited and before accepting any serial traffic. */
    if (cold && !dog && !(boot.early_pc&BIT(13))) {
        uint32_t start=now;
        while (!(GPIOC->IDR&BIT(13)) && now-start<1200) IWDG->KR=0xaaaa;
    }
    if (!cold || dog || !(GPIOC->IDR&BIT(13))) hw_abort(HW_RESET);
    interface_setup();
    uint32_t id=*(volatile uint32_t *)0x1ffff7e8u ^ DWT->CYCCNT ^ boot.reset_flags;
    control_init(&app,id,dog?JF2_RESET_IWDG:cold?JF2_RESET_POR:JF2_RESET_SW);
    app.reset_flags=boot.reset_flags;
    app.early_pc=boot.early_pc;
    uint32_t prev=now-1;
    RcSample sample={0};
    last_sample=now;
    watching=true;
    for (;;) {
        if (prev!=now) {
            prev=now;
            if (!app.job.dma) {
                sample_rails(&sample);
                if (sample.valid) last_sample=sample.at;
            }
            control_poll(&app,sample);
            if (now-last_sample<15) IWDG->KR=0xaaaa;
        }
        if (reason&HW_LINK) {
            take=put;
            app.jf.rx_len=app.jf.route_stage=app.jf.route_mask=app.jf.route_index=0;
            app.jf.rx_overflow=false;
        }
        for (unsigned i=0;i<32 && take!=put && !(reason&HW_LINK);++i) {
            uint8_t b=rx[take&(RX-1)]; ++take;
            control_recv(&app,&b,1);
        }
        led_poll();
        /* Sleep only between inactive cycles. SysTick, USART and EXTI stay live. */
        if (!enabled && !lease_ms && prev==now && put==take && head==tail) {
            __DSB();
            __WFI();
        }
    }
}
