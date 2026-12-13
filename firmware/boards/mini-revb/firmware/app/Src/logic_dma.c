#include "board.h"
#include "dma_workspace.h"
#include "adc.h"
#include "scope.h"
#include "ch446q.h"
#include "console.h"
#include "ws2812.h"
#include "capture.h"

#include "revb.h"

/* TIM3 update -> DMA1 CH3. One IDR read per sample, three bits per port. */
void logic_dma(uint32_t a,uint32_t b,uint32_t c,uint32_t rate,bool packed) {
  if (!ch_enabled() || board_estop_pin() || rate<100000 || rate>6400000) {
    out("LAD requires enabled matrix, 100000..6400000 Hz\r\n");return;
  }
  probe_ch_t p[3]={{.flip=a},{.flip=b},{.flip=c}};
  unsigned y[]={2,3,6},count=0;
  for(unsigned x=0;x<16;x++) for(unsigned i=0;i<3;i++) if(ch_get(7,x,y[i]))return;
  unsigned lo=GPIOB->CRL,hi=GPIOB->CRH;
  GPIOB->CRL=(lo&0xffffff)|0x44000000;
  GPIOB->CRH=(hi&~15U)|4;
  while(count<3 && scope_attach(&p[count],y[count]))count++;
  bool ok=false;
  unsigned cycles=0,ticks=(64000000+rate-1)/rate;
  if(count==3) {
    board_delay_ms(1);
    capture_timer(ticks);
    DMA1_Channel3->CCR=0;
    DMA1->IFCR=DMA_IFCR_CGIF3;
    DMA1_Channel3->CPAR=(uint32_t)&GPIOB->IDR;
    DMA1_Channel3->CMAR=(uint32_t)s_buf;
    DMA1_Channel3->CNDTR=1024;
    DMA1_Channel3->CCR=DMA_CCR_MINC|DMA_CCR_PSIZE_0|DMA_CCR_MSIZE_0|DMA_CCR_PL|DMA_CCR_EN;
    TIM3->DIER=TIM_DIER_UDE;
    CoreDebug->DEMCR|=CoreDebug_DEMCR_TRCENA_Msk; DWT->CTRL|=1;
    /* PB6 rising -> TIM4 TI1FP1 trigger -> TRGO enable -> TIM3 ITR3.
     * The first GPIO DMA request no longer waits on a software edge loop. */
    RCC->APB1ENR|=RCC_APB1ENR_TIM4EN;
    RCC->APB1RSTR|=RCC_APB1RSTR_TIM4RST;
    RCC->APB1RSTR&=~RCC_APB1RSTR_TIM4RST;
    TIM4->CCMR1=1;
    TIM4->CCER=1;
    TIM4->CR2=1U<<TIM_CR2_MMS_Pos;
    TIM3->SMCR=(3U<<TIM_SMCR_TS_Pos)|6U;
    TIM4->SMCR=(5U<<TIM_SMCR_TS_Pos)|6U;
    uint32_t t=DWT->CYCCNT;
    while (!(TIM3->CR1&1) && DWT->CYCCNT-t<32000000 && !board_estop_pin()) {}
    if (TIM3->CR1&1) {
      t=DWT->CYCCNT;
      /* Keep APB2 clear for GPIO DMA rather than polling GPIOA. */
      while (DWT->CYCCNT-t < 1024*ticks) {}
      while (!(DMA1->ISR&DMA_ISR_TCIF3) && DWT->CYCCNT-t < 2048*ticks+64000) {}
      ok=(DMA1->ISR&DMA_ISR_TCIF3)!=0;
      cycles=DWT->CYCCNT-t;
    }
    TIM4->SMCR=0;TIM4->CR1=0;TIM4->CCER=0;TIM4->CR2=0;
    TIM3->SMCR=0;TIM3->CR1=0;TIM3->DIER=0;DMA1_Channel3->CCR=0;
    ws2812_hw_setup();
  }
  while(count){count--;scope_detach(&p[count],y[count]);}
  GPIOB->CRL=lo;GPIOB->CRH=hi;
  if (!ok) {out("LAD timeout\r\n");return;}
  if (cycles>1024*ticks+400) {out("LAD timing error\r\n");return;}
  if (packed) {
    // 8 simultaneous samples per 24-bit group, oldest at bit zero.
    uint32_t *packet=dma_workspace.packet;
    packet[0]=ticks;
    packet[1]=cycles;
    uint8_t *dst=(uint8_t *)(packet+2);
    for(unsigned i=0;i<1024;i+=8) {
      uint32_t bits=0;
      for(unsigned j=0;j<8;j++) bits|=((s_buf[i+j]>>6)&7U)<<(3*j);
      *dst++=bits; *dst++=bits>>8; *dst++=bits>>16;
    }
    RCC->AHBENR|=RCC_AHBENR_CRCEN;
    CRC->CR=1;
    for(unsigned i=0;i<98;i++) CRC->DR=__RBIT(packet[i]);
    packet[98]=~__RBIT(CRC->DR);
    out("LADP 396\r\n");
    board_uart_write((uint8_t *)packet,396);
    out("\r\n");
    return;
  }
  out("LAD %u %u\r\n",ticks,cycles);
  uint8_t *bytes=(uint8_t*)s_buf;
  for(unsigned i=0;i<1024;i++)bytes[i]='0'+((s_buf[i]>>6)&7);
  board_uart_write(bytes,1024);out("\r\n");
}
