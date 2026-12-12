#include "revb.h"
/* Rev B only. Open drain I2C on U307 Y2/Y3, SERIAL-B modem lines released. */
#include "board.h"
#include "console.h"
#include "scope.h"
#include "ch446q.h"
#define SCL (1U<<6)
#define SDA (1U<<7)
static void pause_us(uint32_t us) {
  uint32_t start=DWT->CYCCNT;
  while (DWT->CYCCNT-start < (SystemCoreClock/1000000U)*us) {}
}
static void line(uint32_t mask, bool release) {
  GPIOB->BSRR=release ? mask : mask<<16;
}
static unsigned half_us=5;
static bool rise(void) {
  line(SCL,true);
  uint32_t t=board_millis();
  while (!(GPIOB->IDR&SCL))
    if (board_millis()-t>=3) return false;
  pause_us(half_us);
  return true;
}
static bool send_byte(uint8_t v) {
  for (unsigned i=0;i<8;i++,v<<=1) {
    line(SDA,v&128);
    pause_us(half_us);
    if (!rise()) return false;
    line(SCL,false);
  }
  line(SDA,true);
  pause_us(half_us);
  if (!rise()) return false;
  bool ack=!(GPIOB->IDR&SDA);
  line(SCL,false);
  return ack;
}
static bool transfer(unsigned addr,const uint8_t *data,unsigned n,int page) {
  if (!rise() || !(GPIOB->IDR&SDA)) return false;
  line(SDA,false);pause_us(half_us);line(SCL,false);
  bool ok=send_byte(addr<<1);
  for (unsigned i=0;ok && i<n;i++) ok=send_byte(data[i]);
  if (page>=0) {
    for (unsigned x=0;ok && x<128;x++) {
      /* Sparse 3x JF logo, repeated vertically for 32 and 64 row panels. */
      static const uint8_t glyph[]={0x20,0x40,0x41,0x3f,1,0,0,0x7f,9,9,9,1};
      uint8_t b=0;
      for (unsigned bit=0;bit<8;bit++) {
        unsigned y=(page%4)*8+bit;
        if (x>=46 && x<82 && y>=5 && y<26 &&
            (glyph[(x-46)/3] & (1U<<((y-5)/3)))) b|=1U<<bit;
      }
      ok=send_byte(b);
    }
  }
  line(SCL,false);line(SDA,false);pause_us(half_us);
  bool stop=rise();
  line(SDA,true);pause_us(half_us);
  return ok && stop && (GPIOB->IDR&SDA);
}
static bool pattern(unsigned addr) {
  static const uint8_t init[]={0,0xae,0xd5,0x80,0xa8,63,0xd3,0,0x40,0x8d,0x14,
    0xad,0x8b,0xa1,0xc8,0xda,0x12,0x81,0x08,0xd9,0x22,0xdb,0x20,0xa4,0xa6};
  if (!transfer(addr,init,sizeof(init),-1)) return false;
  for (int page=0;page<8;page++) {
    uint8_t pos[]={0,0xb0|page,0,0x10}, ctl=0x40;
    if (!transfer(addr,pos,sizeof(pos),-1) || !transfer(addr,&ctl,1,page)) return false;
  }
  uint8_t on[]={0,0xaf};
  return transfer(addr,on,2,-1);
}
static uint8_t shadow[4][128];
static unsigned refresh;

static void bus_prepare(void) {
  CoreDebug->DEMCR|=CoreDebug_DEMCR_TRCENA_Msk;
  DWT->CTRL|=DWT_CTRL_CYCCNTENA_Msk;
  AFIO->MAPR=(AFIO->MAPR&~AFIO_MAPR_SWJ_CFG)|AFIO_MAPR_SWJ_CFG_JTAGDISABLE;
  GPIOA->CRH=(GPIOA->CRH&0x0fffffffU)|0x40000000U;
  line(SCL|SDA,true);
  GPIOB->CRL=(GPIOB->CRL&0xffffffU)|0x66000000U;
}
static void bus_enable(void) {
    GPIOA->BSRR=1U<<15;
    GPIOA->CRH=(GPIOA->CRH&0x0fffffffU)|0x20000000U;
    pause_us(50);
}
static void bus_restore(void) {
  half_us=5;
  GPIOA->CRH=(GPIOA->CRH&0x0fffffffU)|0x40000000U;
  GPIOB->CRL=(GPIOB->CRL&0xffffffU)|0x44000000U;
}

void revb_i2c(uint32_t scl,uint32_t sda,bool oled) {
  refresh=0;
  probe_ch_t a={.flip=scl}, b={.flip=sda};
  if (!ch_enabled() || board_estop_pin()) {out("matrix unavailable\r\n");return;}
  for (unsigned x=0;x<CH_X;x++)
    if (ch_get(scl/8+1,x,scl%8)||ch_get(sda/8+1,x,sda%8)||
        ch_get(CH_SVC,x,2)||ch_get(CH_SVC,x,3)) {out("I2C busy\r\n");return;}
  bus_prepare();
  bool ca=scope_attach(&a,2), cb=ca && scope_attach(&b,3);
  if (cb) {
    bus_enable();
    unsigned found=0;
    if ((GPIOB->IDR&(SCL|SDA))!=(SCL|SDA)) out("I2C stuck low\r\n");
    else for (unsigned addr=oled?60:8;addr<=(oled?61:119);addr++) {
      if (transfer(addr,NULL,0,-1)) {
        found++;out("ACK %02X\r\n",addr);
        if (oled) {out("OLED %s\r\n",pattern(addr)?"1024 ACK":"failed");break;}
      }
    }
    out("I2C found=%u\r\n",found);
  } else out("no free bus\r\n");
  bus_restore();
  if (cb) scope_detach(&b,3);
  if (ca) scope_detach(&a,2);
}

// Rev B fixture only. Require exactly three paths per rail, no other nets.
bool panel_rails(void) {
  if (!ch_enabled() || board_estop_pin() || ch_count_on()!=12) return false;
  unsigned g=0,v=0;
  for (unsigned x=0;x<16;x++) {
    bool ground=ch_get(4,x,0) && ch_get(6,x,0); // D17-D1
    bool power=ch_get(5,x,4) && ch_get(6,x,1);  // D16-D2
    if (ground && power) return false;
    g+=ground;v+=power;
  }
  return g==3 && v==3;
}

// Vertical columns, LSB at top. Keep the display sparse at low contrast.
static const uint8_t font[][5]={
 {62,81,73,69,62},{0,66,127,64,0},{98,81,73,73,70},{34,65,73,73,54},
 {24,20,18,127,16},{39,69,69,69,57},{60,74,73,73,48},{1,113,9,5,3},
 {54,73,73,73,54},{6,73,73,41,30},
 {126,9,9,9,126},{127,73,73,73,54},{62,65,65,65,34},{127,65,65,34,28},
 {127,73,73,73,65},{127,9,9,9,1},{62,65,73,73,122},{127,8,8,8,127},
 {0,65,127,65,0},{32,64,65,63,1},{127,8,20,34,65},{127,64,64,64,64},
 {127,2,12,2,127},{127,4,8,16,127},{62,65,65,65,62},{127,9,9,9,6},
 {62,65,81,33,94},{127,9,25,41,70},{38,73,73,73,50},{1,1,127,1,1},
 {63,64,64,64,63},{31,32,64,32,31},{127,32,24,32,127},{99,20,8,20,99},
 {3,4,120,4,3},{97,81,73,69,67},{0,96,96,0,0},{8,8,8,8,8}
};
static bool render_panel(const char *s,bool init) {
  static const uint8_t setup[]={0,0xae,0xd5,0x80,0xa8,63,0xd3,0,0x40,0x8d,0x14,
    0xad,0x8b,0xa1,0xc8,0xda,0x12,0x81,0x02,0xd9,0x22,0xdb,0x20,0xa4,0xa6};
  bool full=init || !refresh;
  if(init && !transfer(60,setup,sizeof(setup),-1)) return false;
  for(unsigned page=0;page<8;page++) {
    if(!init && (page&1))continue;
    uint8_t pos[]={0,0xb0|page,0,0x10}, data[129]={0x40};
    if(!(page&1)){
      unsigned x=5;
      while(*s && *s!='/'){
        char c=*s++;
        unsigned idx=c>='0'&&c<='9'?c-'0':c>='A'&&c<='Z'?c-'A'+10:c=='.'?36:c=='-'?37:38;
        if(idx<38 && x<=124)for(unsigned j=0;j<5;j++)data[x+j]=font[idx][j];
        x+=7;
      }
      if(*s)s++;
    }
    // Track acknowledged pixels. Include cleared columns when text shrinks.
    unsigned left=0,right=128;
    uint8_t *prev=shadow[page/2];
    if(!full) {
      while(left<right && prev[left]==data[left+1]) left++;
      while(right>left && prev[right-1]==data[right]) right--;
      if(left==right) continue;
      pos[2]=left&15;
      pos[3]|=left>>4;
      data[left]=0x40;
    }
    if(!transfer(60,pos,sizeof pos,-1) ||
       !transfer(60,data+left,right-left+1,-1)) return false;
    if(!(page&1)) __builtin_memcpy(prev+left,data+left+1,right-left);

  }
  uint8_t on[]={0,0xaf};
  return !init || transfer(60,on,2,-1);
}

void panel_write(const char *s,bool init) {
  if(!s || !panel_rails()) {out("PANEL rails\r\n");return;}
  probe_ch_t a={.flip=42}, b={.flip=43};
  bus_prepare();
  bool ca=scope_attach(&a,2),cb=ca && scope_attach(&b,3),ok=false;
  if (cb) {
    bus_enable();
    half_us=2; // only for the fixed OLED fixture
    ok=render_panel(s,init);
    // Periodically repaint all text columns without toggling display power.
    refresh=ok ? (init ? 1 : (refresh+1)%32) : 0;
  }
  bus_restore();
  if(cb)scope_detach(&b,3);
  if(ca)scope_detach(&a,2);
  out("PANEL %s\r\n",ok?"ACK":"NACK");
}
