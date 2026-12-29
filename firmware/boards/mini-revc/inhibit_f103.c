#include "inhibit_f103.h"
#include "stm32f1xx.h"

#if !defined(JF2_MINI_REVC) || defined(JF2_MINI_REVB) || !defined(STM32F103xB)
#error "Mini Rev C STM32F103xB only"
#endif
#define BIT(n) (1u << (n))
enum { ANALOG=0, OUT_PP_2MHZ=2, FLOATING=4, OUT_OD_2MHZ=6 };

static void mode(GPIO_TypeDef *port, unsigned pin, unsigned value)
{
    volatile uint32_t *cr = pin<8 ? &port->CRL : &port->CRH;
    unsigned shift=(pin&7u)*4u;
    *cr=(*cr & ~(15u<<shift)) | (value<<shift);
}

void rc_cut_outputs(void)
{
    /* PB5 high masks EN. PA8 released resets CH. PA11/12 low. */
    GPIOB->BSRR=BIT(5);
    GPIOA->BSRR=BIT(8) | ((BIT(11)|BIT(12))<<16);
}

void rc_release_probes(void)
{
    mode(GPIOB,8,FLOATING);
    mode(GPIOB,3,FLOATING);
    mode(GPIOA,15,FLOATING);
    mode(GPIOB,6,FLOATING);
    mode(GPIOB,7,FLOATING);
}

RcBootSample rc_boot_inhibited(void)
{
    RCC->APB2ENR |= RCC_APB2ENR_AFIOEN | RCC_APB2ENR_IOPAEN |
                    RCC_APB2ENR_IOPBEN | RCC_APB2ENR_IOPCEN;
    (void)RCC->APB2ENR;
    rc_cut_outputs(); /* preload before changing direction */
    mode(GPIOB,5,OUT_PP_2MHZ);
    mode(GPIOA,8,OUT_OD_2MHZ);
    mode(GPIOA,11,OUT_PP_2MHZ);
    mode(GPIOA,12,OUT_PP_2MHZ);

    for (unsigned n=13;n<=15;++n) mode(GPIOC,n,FLOATING);
    RcBootSample sample={RCC->CSR, GPIOC->IDR, RCC->BDCR};

    /* Reset-time only. No other AF remaps yet. Leave SWD intact. */
    GPIOB->BSRR=BIT(4);
    rc_release_probes();
    AFIO->MAPR=AFIO_MAPR_SWJ_CFG_JTAGDISABLE;
    mode(GPIOB,4,OUT_PP_2MHZ);
    for (unsigned n=0;n<=6;++n) mode(GPIOA,n,ANALOG);
    GPIOA->BSRR=BIT(7)<<16;
    mode(GPIOA,7,OUT_PP_2MHZ);
    const unsigned lines=BIT(0)|BIT(1)|BIT(10)|BIT(11)|BIT(12)|BIT(13)|BIT(14)|BIT(15);
    GPIOB->BSRR=lines<<16;
    for (unsigned n=0;n<16;++n)
        if (lines & BIT(n)) mode(GPIOB,n,OUT_PP_2MHZ);
    /* OE remains masked. Never unmask before a complete zero frame, board
     * identification, reset validation and a new authorized plan. */
    return sample;
}
