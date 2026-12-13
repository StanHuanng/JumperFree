/* Rev B: legacy 115200 until explicitly negotiated. One command in flight.
 * Fast frames: J + eight lowercase CRC32 hex digits + space + payload + LF.
 * CRC covers payload only. The JF2 core and transaction CRC are unchanged. */
#include "fast_link.h"
#include "board.h"
#include "jf2_state.h"
#include <string.h>

static uint32_t last_ms, normal_brr;
static bool active;
static void change(uint32_t brr)
{
  while (!(USART1->SR & USART_SR_TC)) {}
  USART1->BRR=brr;
  active=brr==16U;
  last_ms=board_millis();
}

bool fast_active(void) {return active;}

bool fast_expired(void)
{
  if (!active || board_millis()-last_ms < 6000U) return false;
  change(normal_brr);
  return true;
}

static void prefix(char *dst, const void *p, size_t n)
{
  uint32_t crc=jf2_crc32(p,n,0);
  dst[0]='J';
  for (unsigned i=8;i>0;i--,crc>>=4) dst[i]="0123456789abcdef"[crc&15U];
  dst[9]=' ';
}

bool fast_accept(char *line,size_t *length)
{
  size_t n=*length;
  if (!active) {
    if (n!=6 || memcmp(line,"JFAST4",6)!=0) return true;
    if (SystemCoreClock==64000000U && board_boot()->hse_ok) {
      normal_brr=USART1->BRR;
      board_uart_write((const uint8_t *)"JFAST4\n",7);
      change(16U);
    }
    return false;
  }
  if (n<=10 || n>JF2_FRAME_MAX+9U) return false;
  char tag[10];
  prefix(tag,line+10,n-10);
  if (memcmp(tag,line,10)!=0) return false;
  last_ms=board_millis();
  n-=10;
  memmove(line,line+10,n);
  *length=n;
  if (n==5 && !memcmp(line,"JSLOW",5)) {
    fast_reply((const uint8_t *)"JSLOW\n",6);
    change(normal_brr);
    return false;
  }
  return true;
}

void fast_reply(const uint8_t *line,size_t n)
{
  if (active && n && line[n-1]=='\n') {
    char tag[10];
    prefix(tag,line,n-1);
    board_uart_write((const uint8_t *)tag,sizeof(tag));
  }
  board_uart_write(line,n);
}
