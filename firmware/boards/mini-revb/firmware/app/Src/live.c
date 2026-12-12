/* Lab mode: exclusive use of the empty matrix, 115200 console on exit.
 * ADC1/ADC2 regular simultaneous, one 32-bit DMA word per trigger.
 * No allocation: DMA halves share the old scope's 2 KiB buffer. */
#include "board.h"
#include "dma_workspace.h"
#include "adc.h"
#include "scope.h"
#include "ch446q.h"
#include "console.h"
#include "ws2812.h"
#include "capture.h"
#include "jf2_link.h"
#include "fast_link.h"

void capture_timer(uint32_t ticks) {
  RCC->APB1ENR |= RCC_APB1ENR_TIM3EN;
  TIM3->CR1=0; TIM3->DIER=0; TIM3->PSC=0; TIM3->ARR=ticks-1;
  TIM3->CR2=2U<<TIM_CR2_MMS_Pos;
  TIM3->EGR=TIM_EGR_UG; TIM3->SR=0;
}
static void setbaud(uint32_t brr) {
  while (!(USART1->SR & USART_SR_TC)) {}
  USART1->BRR=brr;
}
static bool waitflag(uint32_t flag, uint32_t ms) {
  uint32_t start=board_millis();
  while (!(DMA1->ISR & flag)) {
    if (board_millis()-start>ms || board_estop_pin() || board_uart_pending()) return false;
  }
  return true;
}
// ADC1 and ADC2 are right aligned. Four pairs occupy exactly three words.
static inline uint32_t pair12(const uint16_t *p) {
  return p[0] | ((uint32_t)p[1]<<12);
}
static bool frame(const uint16_t *p, unsigned n, unsigned seq, unsigned ticks,
                  unsigned mv, unsigned elapsed) {
  // Burst capture overlaps the previous transmit. Continuous mode can also
  // overlap packing, since the inactive packet bank is already available.
  uint32_t *tx=dma_workspace.packet+(n==256 && (seq&1) ? 198 : 0);
  if (n==512 && seq && !waitflag(DMA_ISR_TCIF4,40)) return false;
  tx[0]=0x3446464a; tx[1]=seq; tx[2]=ticks; tx[3]=mv; tx[4]=elapsed;
  CRC->CR=1;
  for (unsigned i=0;i<5;i++) CRC->DR=__RBIT(tx[i]);
  uint32_t *dst=tx+6;
  for (unsigned i=0;i<n;i+=4,p+=8) {
    uint32_t a=pair12(p), b=pair12(p+2), c=pair12(p+4), d=pair12(p+6);
    uint32_t x=a|(b<<24), y=(b>>8)|(c<<16), z=(c>>16)|(d<<8);
    *dst++=x; CRC->DR=__RBIT(x);
    *dst++=y; CRC->DR=__RBIT(y);
    *dst++=z; CRC->DR=__RBIT(z);
  }
  tx[5]=~__RBIT(CRC->DR);
  if (n==256 && seq && !waitflag(DMA_ISR_TCIF4,40)) return false;
  DMA1_Channel4->CCR=0;
  DMA1->IFCR=DMA_IFCR_CGIF4;
  DMA1_Channel4->CPAR=(uint32_t)&USART1->DR;
  DMA1_Channel4->CMAR=(uint32_t)tx;
  DMA1_Channel4->CNDTR=n*3+24;
  USART1->CR3|=USART_CR3_DMAT;
  __DMB();
  DMA1_Channel4->CCR=DMA_CCR_DIR|DMA_CCR_MINC|DMA_CCR_EN;
  return true;
}
#include "revb.h"
void live_run(uint32_t a,uint32_t b,uint32_t baud,uint32_t rate,uint32_t frames,bool loop,bool panel) {
  if (fast_active() && (frames>32U || rate<25000U || baud!=4000000U)) {
    out("LIVE fast mode bounds\r\n");return;
  }
  if (!ch_enabled() || (panel ? !panel_rails() : ch_count_on()!=0) || board_estop_pin() || rate<2000 || rate>688172 ||
      !frames || frames>10000 || (baud!=1000000 && baud!=2000000 && baud!=4000000)) {
    out("LIVE invalid or matrix busy\r\n"); return;
  }
  probe_ch_t pa={.flip=a},pb={.flip=b};
  if (!scope_attach_clip(&pa,4)) return;
  if (!scope_attach_clip(&pb,5)) {scope_detach(&pa,4);return;}
  /* Empty matrix, measurement on X15/X14. Test SERIAL-B on isolated X0. */
  if(loop) {ch_write(7,0,1,true);ch_write(7,0,0,true);}
  uint32_t ticks=(64000000U+rate-1)/rate;
  bool burst=rate>128000;
  // Leave ample time for the JF2 heartbeat between OLED refreshes.
  if(panel && frames>(burst?100U:rate/300U)) frames=burst?100U:rate/300U;
  uint32_t mv=adc_vdda_mv(adc_read(17,32));
  uint32_t saved=USART1->BRR,smpr=ADC1->SMPR2,done=0;
  const char *status="sync";
  RCC->AHBENR|=RCC_AHBENR_CRCEN;
  RCC->APB2ENR|=RCC_APB2ENR_ADC2EN;
  ADC2->CR2=ADC_CR2_ADON;
  board_delay_ms(3);
  ADC2->CR2|=ADC_CR2_RSTCAL;
  while (ADC2->CR2&ADC_CR2_RSTCAL) {}
  ADC2->CR2|=ADC_CR2_CAL;
  while (ADC2->CR2&ADC_CR2_CAL) {}
  capture_timer(ticks);
  CoreDebug->DEMCR|=CoreDebug_DEMCR_TRCENA_Msk;
  DWT->CTRL|=DWT_CTRL_CYCCNTENA_Msk;
  out("LIVE READY\r\n");
  bool direct=saved==16U && baud==4000000U;
  uint32_t *parity=direct && frames>1 ? jf2_capture_parity() : NULL;
  unsigned words=burst ? 390U : 198U;
  if (!direct) setbaud(64000000U/baud);
  uint32_t start=board_millis();
  uint8_t c=direct ? 0x55 : 0;
  while (!direct && !board_uart_read(&c,1) && board_millis()-start<700) {}
  if (c!=0x55) goto finish;
  unsigned smp=ticks>=134?1:0;
  ADC1->SMPR2=(smpr&~7U)|smp;
  ADC2->SMPR2=smp<<15;
  ADC1->SQR1=ADC2->SQR1=0;
  ADC1->SQR3=0; ADC2->SQR3=5;
  ADC1->CR1=6U<<ADC_CR1_DUALMOD_Pos;
  ADC2->CR2=ADC_CR2_ADON|ADC_CR2_EXTTRIG|ADC_CR2_EXTSEL;
  ADC1->CR2=ADC_CR2_ADON|ADC_CR2_TSVREFE|ADC_CR2_DMA|ADC_CR2_EXTTRIG|(4U<<ADC_CR2_EXTSEL_Pos);
  DMA1_Channel1->CCR=0;
  DMA1_Channel1->CPAR=(uint32_t)&ADC1->DR;
  DMA1_Channel1->CMAR=(uint32_t)s_buf;
  status="ok";
  uint32_t t0=0;
  while (done<frames && board_millis()-start<12000) {
    if (burst || !done) {
      DMA1->IFCR=DMA_IFCR_CGIF1;
      DMA1_Channel1->CNDTR=512;
      DMA1_Channel1->CCR=DMA_CCR_MINC|DMA_CCR_PSIZE_1|DMA_CCR_MSIZE_1|DMA_CCR_PL|
        (burst?0:DMA_CCR_CIRC)|DMA_CCR_EN;
      TIM3->CNT=0;
      t0=DWT->CYCCNT;
      TIM3->CR1=TIM_CR1_CEN;
    }
    bool second=burst || (done&1);
    uint32_t flag=second?DMA_ISR_TCIF1:DMA_ISR_HTIF1;
    if (!waitflag(flag,300)) {status="stop";break;}
    uint32_t elapsed=DWT->CYCCNT-t0;
    if (burst) {TIM3->CR1=0;DMA1_Channel1->CCR=0;}
    DMA1->IFCR=flag;
    if (!frame(s_buf+(!burst && second?512:0),burst?512:256,done,ticks,mv,elapsed)) {
      status="tx";break;
    }
    if (parity) {
      /* DMA reads the same immutable words concurrently. Protect the entire
       * frame, including sequence, timing and its original end-to-end CRC. */
      const uint32_t *sent=dma_workspace.packet+(!burst && second ? 198U : 0U);
      if (!done) __builtin_memcpy(parity,sent,4U*words);
      else for (unsigned i=0;i<words;i++) parity[i]^=sent[i];
    }
    done++;
    if (!burst && (DMA1->ISR&(second?DMA_ISR_HTIF1:DMA_ISR_TCIF1))) {status="overrun";break;}
  }
finish:
  TIM3->CR1=0;DMA1_Channel1->CCR=0;
  if ((DMA1_Channel4->CCR&DMA_CCR_EN) && !waitflag(DMA_ISR_TCIF4,40)) status="tx";
  DMA1_Channel4->CCR=0;
  USART1->CR3&=~USART_CR3_DMAT;
  ADC1->CR1=0;
  ADC1->CR2=ADC_CR2_ADON|ADC_CR2_TSVREFE|ADC_CR2_EXTTRIG|ADC_CR2_EXTSEL;
  ADC1->SMPR2=smpr;ADC2->CR2=0;
  (void)ADC1->DR;
  scope_detach(&pb,5);scope_detach(&pa,4);
  if(loop) {ch_write(7,0,0,false);ch_write(7,0,1,false);}
  if (parity && done==frames && status[0]=='o' && !board_estop_pin())
    board_uart_write((const uint8_t *)parity,words*4U);
  if (!direct) {setbaud(saved);board_delay_ms(15);}
  out("LIVE END %lu %s\r\n",(unsigned long)done,status);
}
