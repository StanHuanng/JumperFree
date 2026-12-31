#include "target.h"
#include "jf2_board.h"
#include <string.h>

static bool logic_mode;
static uint8_t pixels[48][3], slots[4+48*24+180];
static bool dirty=true, sending;
static volatile bool pwm;
static uint32_t sent;

void hw_bias(int direction)
{
    __disable_irq();
    if (hw_trip()) direction=0;
    if (direction) GPIOB->BSRR=direction>0 ? BIT(3) : BIT(19);
    GPIOB->CRL=(GPIOB->CRL & ~(15u<<12)) | ((direction ? 2u : 4u)<<12);
    __enable_irq();
}

bool hw_sources_off(void)
{
    return !pwm && ((GPIOB->CRL>>12)&15u)==4 && (GPIOB->CRL>>24)==0x44 &&
           (GPIOB->CRH&15u)==4;
}

void hw_led(unsigned pixel,uint8_t r,uint8_t g,uint8_t b)
{
    if (pixel>=48) return;
    uint8_t grb[]={g,r,b};
    if (memcmp(pixels[pixel],grb,3)) {
        memcpy(pixels[pixel],grb,3);
        dirty=true;
    }
}

void led_poll(void)
{
    if (pwm) return;
    if (sending) {
        if ((DMA1->ISR&DMA_ISR_TEIF7) || hw_now()-sent>=8) hw_abort(HW_DMA);
        else if (!(DMA1->ISR&DMA_ISR_TCIF7)) return;
        TIM4->CR1=0; TIM4->DIER=0; DMA1_Channel7->CCR=0;
        sending=false;
    }
    if (!dirty) return;
    dirty=false;
    uint8_t *dst=slots+4;
    for (unsigned j=0;j<48;++j) for (unsigned k=0;k<3;++k) {
        unsigned v=(pixels[j][k]*JF2_BRIGHTNESS_CAP+127u)/255u;
        for (int b=7;b>=0;--b) *dst++=(v&(1u<<b)) ? 64 : 26;
    }
    TIM4->PSC=0; TIM4->ARR=89; TIM4->CCR4=0;
    TIM4->CCMR2=(6u<<TIM_CCMR2_OC4M_Pos)|TIM_CCMR2_OC4PE;
    TIM4->CCER=TIM_CCER_CC4E;
    TIM4->CNT=0; TIM4->EGR=TIM_EGR_UG;
    GPIOB->CRH|=0xf0u;
    DMA1->IFCR=DMA_IFCR_CGIF7;
    DMA1_Channel7->CPAR=(uint32_t)&TIM4->CCR4;
    DMA1_Channel7->CMAR=(uint32_t)slots;
    DMA1_Channel7->CNDTR=sizeof slots;
    __DMB();
    DMA1_Channel7->CCR=DMA_CCR_DIR|DMA_CCR_MINC|DMA_CCR_PSIZE_0|DMA_CCR_PL_1|DMA_CCR_EN;
    TIM4->DIER=TIM_DIER_UDE;
    TIM4->CR1=TIM_CR1_ARPE|TIM_CR1_CEN;
    sent=hw_now();
    sending=true;
}

bool hw_pwm_ready(void) { return !sending && !dirty && !pwm; }

bool hw_pwm(unsigned duty)
{
    if (!hw_pwm_ready() || duty<50 || duty>950) return false;
    __disable_irq();
    if (hw_trip()) { __enable_irq(); return false; }
    pwm=true;
    TIM4->CR1=0; TIM4->DIER=0; TIM4->CCER=0;
    TIM4->PSC=0; TIM4->ARR=6399; /* 64 MHz / 6400, both pulses >= 5 us. */
    TIM4->CCR3=(6400u*duty+500u)/1000u;
    TIM4->CCMR2=(6u<<TIM_CCMR2_OC3M_Pos)|TIM_CCMR2_OC3PE;
    TIM4->EGR=TIM_EGR_UG; TIM4->CCER=TIM_CCER_CC3E;
    GPIOB->CRH=(GPIOB->CRH & ~15u) | 10u;
    TIM4->CR1=TIM_CR1_CEN;
    __enable_irq();
    return !hw_trip();
}

/* End a normal burst at the period boundary. Faults and cancellation cut it immediately. */
bool hw_pwm_finish(void)
{
    if (!pwm || hw_trip()) return false;
    TIM4->CCR3=0;
    TIM4->SR=0;
    uint32_t start=DWT->CYCCNT;
    while (!(TIM4->SR&TIM_SR_UIF))
        if (hw_trip() || DWT->CYCCNT-start>7680u) return false;
    return !hw_trip();
}

void hw_drive_off(void)
{
    if (pwm) {
        GPIOB->CRH=(GPIOB->CRH & ~15u) | 4u;
        TIM4->CCER=0; TIM4->CR1=0;
        pwm=false;
    }
    /* Deassert open-drain drivers first. Never enable an internal pull-up. */
    GPIOB->CRL=(GPIOB->CRL & 0x00ff0fffu) | 0x44004000u;
}

static bool clock_high(void)
{
    GPIOB->BSRR=BIT(6);
    uint32_t start=DWT->CYCCNT;
    while (!(GPIOB->IDR & BIT(6)))
        if (hw_trip() || DWT->CYCCNT-start>=640u) return false;
    return !hw_trip();
}

/* Single address-only write. A lost arbitration must not generate STOP. */
int hw_address(unsigned address)
{
    const unsigned lines=BIT(6)|BIT(7);
    for (unsigned i=0;i<12;++i) {
        if ((GPIOB->IDR & lines)!=lines || hw_trip()) return -1;
        delay_us(1);
    }
    __disable_irq();
    if (hw_trip() || (GPIOB->IDR & lines)!=lines) { __enable_irq(); return -1; }
    GPIOB->BSRR=lines;
    GPIOB->CRL=(GPIOB->CRL & 0xffffffu) | 0x66000000u;
    __enable_irq();
    GPIOB->BSRR=BIT(23); delay_us(6);
    if ((GPIOB->IDR & lines)!=BIT(6)) return -1;
    int ack=0;
    for (unsigned i=0;i<9;++i) {
        bool high=i==8 || ((address<<1)&(128u>>i));
        GPIOB->BSRR=BIT(22); delay_us(3);
        if (hw_trip() || (GPIOB->IDR & BIT(6))) return -1;
        GPIOB->BSRR=high ? BIT(7) : BIT(23); delay_us(4);
        if (!clock_high()) return -1;
        delay_us(5);
        if (hw_trip() || !(GPIOB->IDR & BIT(6))) return -1;
        bool sda=(GPIOB->IDR & BIT(7))!=0;
        if (i<8 && sda!=high) return -1;
        if (i==8) ack=!sda;
    }
    GPIOB->BSRR=BIT(22); delay_us(3);
    GPIOB->BSRR=BIT(23); delay_us(4);
    if (!clock_high()) return -1;
    delay_us(5);
    GPIOB->BSRR=BIT(7); delay_us(6);
    return !hw_trip() && (GPIOB->IDR & lines)==lines ? ack : -1;
}

static bool calibrate(ADC_TypeDef *a)
{
    uint32_t start=hw_now();
    a->CR2|=ADC_CR2_RSTCAL;
    while (a->CR2&ADC_CR2_RSTCAL) if (hw_now()-start>5) return false;
    a->CR2|=ADC_CR2_CAL;
    while (a->CR2&ADC_CR2_CAL) if (hw_now()-start>5) return false;
    return true;
}

void hw_cancel(void)
{
    TIM3->CR1=0; TIM3->DIER=0;
    DMA1_Channel1->CCR=0; DMA1_Channel3->CCR=0;
    DMA1->IFCR=DMA_IFCR_CGIF1|DMA_IFCR_CGIF3;
    ADC1->CR1=0;
    ADC1->CR2=ADC_CR2_ADON|ADC_CR2_TSVREFE|ADC_CR2_EXTSEL|ADC_CR2_EXTTRIG;
    ADC2->CR2=ADC_CR2_ADON;
    ADC1->SMPR2=0x3fffffffu;
    ADC1->SMPR1=7u<<ADC_SMPR1_SMP17_Pos;
    ADC1->SQR1=0;
    delay_us(30);
    (void)ADC1->DR;
}

bool adc_setup(void)
{
    RCC->APB2ENR|=RCC_APB2ENR_ADC1EN|RCC_APB2ENR_ADC2EN;
    RCC->APB1ENR|=RCC_APB1ENR_TIM3EN|RCC_APB1ENR_TIM4EN;
    RCC->AHBENR|=RCC_AHBENR_DMA1EN;
    ADC1->CR2=ADC_CR2_ADON|ADC_CR2_TSVREFE;
    ADC2->CR2=ADC_CR2_ADON;
    delay_us(2000);
    if (!calibrate(ADC1) || !calibrate(ADC2)) return false;
    hw_cancel();
    return true;
}

static int read_adc(unsigned channel)
{
    ADC1->SQR3=channel;
    (void)ADC1->DR;
    ADC1->CR2|=ADC_CR2_SWSTART;
    uint32_t start=DWT->CYCCNT;
    while (!(ADC1->SR&ADC_SR_EOC)) if (DWT->CYCCNT-start>6400) return -1;
    return (int)(ADC1->DR&4095u);
}

bool hw_off_confirmed(void)
{
    return (GPIOB->IDR&BIT(5)) && (GPIOA->IDR&BIT(8)) &&
           !(GPIOA->IDR&(BIT(11)|BIT(12)));
}

void sample_rails(RcSample *out)
{
    int raw[7];
    int ref=read_adc(17);
    out->valid=false;
    if (ref<1200 || ref>1800) return;
    int vd=1200*4095/ref;
    for (unsigned ch=0;ch<7;++ch) {
        int n=read_adc(ch);
        if (n<0) return;
        if (ch==4) out->id=(uint32_t)n;
        raw[ch]=(vd*n+2047)/4095;
    }
    *out=(RcSample){
        .vdda=vd,.v5=2*raw[2],.vee=vd-(vd-raw[3])*57/10,
        .battery=2*raw[6],.shunt=raw[1],.id=out->id,
        .a=(raw[0]*10000-5592*vd)/2516,.b=(raw[5]*10000-5592*vd)/2516,
        .estop=!(GPIOC->IDR&BIT(13)),.pg=(GPIOC->IDR&BIT(14))!=0,
        .fault=!(GPIOC->IDR&BIT(15)),.valid=true,.at=hw_now(),
        .off=hw_off_confirmed()
    };
}

bool hw_burst(RcCapture *buf,bool logic,unsigned ticks)
{
    if (hw_trip()) return false;
    logic_mode=logic;
    TIM3->CR1=0; TIM3->DIER=0; TIM3->PSC=0; TIM3->ARR=ticks-1;
    TIM3->CR2=2u<<TIM_CR2_MMS_Pos;
    TIM3->EGR=TIM_EGR_UG; TIM3->SR=0;
    if (logic) {
        DMA1->IFCR=DMA_IFCR_CGIF3;
        DMA1_Channel3->CPAR=(uint32_t)&GPIOB->IDR;
        DMA1_Channel3->CMAR=(uint32_t)buf;
        DMA1_Channel3->CNDTR=512;
        DMA1_Channel3->CCR=DMA_CCR_MINC|DMA_CCR_PSIZE_0|DMA_CCR_MSIZE_0|DMA_CCR_PL|DMA_CCR_EN;
        TIM3->DIER=TIM_DIER_UDE;
    } else {
        ADC1->SMPR2=1; ADC2->SMPR2=1u<<15;
        ADC1->SQR3=0; ADC2->SQR3=5;
        ADC1->CR1=6u<<ADC_CR1_DUALMOD_Pos;
        ADC2->CR2=ADC_CR2_ADON|ADC_CR2_EXTTRIG|ADC_CR2_EXTSEL;
        ADC1->CR2=ADC_CR2_ADON|ADC_CR2_TSVREFE|ADC_CR2_DMA|ADC_CR2_EXTTRIG|(4u<<ADC_CR2_EXTSEL_Pos);
        DMA1->IFCR=DMA_IFCR_CGIF1;
        DMA1_Channel1->CPAR=(uint32_t)&ADC1->DR;
        DMA1_Channel1->CMAR=(uint32_t)buf;
        DMA1_Channel1->CNDTR=256;
        DMA1_Channel1->CCR=DMA_CCR_MINC|DMA_CCR_PSIZE_1|DMA_CCR_MSIZE_1|DMA_CCR_PL|DMA_CCR_EN;
    }
    __DMB();
    TIM3->CR1=TIM_CR1_CEN;
    return true;
}

int hw_complete(void)
{
    uint32_t flags=DMA1->ISR;
    if (flags&(logic_mode?DMA_ISR_TEIF3:DMA_ISR_TEIF1)) return -1;
    if (!(flags&(logic_mode?DMA_ISR_TCIF3:DMA_ISR_TCIF1))) return 0;
    __DMB();
    return 1;
}
