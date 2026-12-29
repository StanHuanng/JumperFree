/* The last flash page is calibration. Only the two preceding pages
 * belong to this journal. A valid commit marker is written last. */
#include "boot_light.h"
#include "platform.h"
#include "routing.h"
#include "jf2_state.h"
#include <string.h>
#include <stddef.h>
#ifdef STM32F103xB
#include "target.h"
extern uint16_t _lights_start[];
#define STORAGE ((volatile uint16_t *)_lights_start)
#else
uint16_t boot_test_flash[1024];
int boot_test_budget=-1;
#define STORAGE boot_test_flash
#endif

typedef struct {
    uint32_t sequence;
    BootLight value;
    uint16_t format;
    uint32_t crc;
    uint16_t reserved[3], commit;
} Record;
_Static_assert(sizeof(Record)==24 && offsetof(Record,commit)==22,"journal layout");
enum { PAGE=512, WORDS=12, SLOTS=PAGE/WORDS, MARK=0x51ac };

bool boot_valid(BootLight v)
{
    return v.mode<=3 && v.brightness>=1 && v.brightness<=100 && v.speed>=1 && v.speed<=100;
}
static unsigned offset(unsigned slot)
{
    return slot/SLOTS*PAGE+(slot%SLOTS)*WORDS;
}
static bool blank(unsigned slot)
{
    for (unsigned i=0;i<WORDS;i++) if (STORAGE[offset(slot)+i]!=0xffff) return false;
    return true;
}
static int latest(Record *out)
{
    int last=-1;
    for (unsigned i=0;i<2*SLOTS;i++) {
        unsigned pos=offset(i);
        if (STORAGE[pos+WORDS-1]!=MARK) continue;
        Record rec;
        memcpy(&rec,(const void *)&STORAGE[pos],sizeof rec);
        if (rec.format!=1 || !boot_valid(rec.value) ||
            rec.crc!=jf2_crc32(&rec,offsetof(Record,crc),0)) continue;
        if (last<0 || (int32_t)(rec.sequence-out->sequence)>0) {
            *out=rec;
            last=(int)i;
        }
    }
    return last;
}
bool boot_load(BootLight *out)
{
    Record rec;
    if (latest(&rec)<0) return false;
    *out=rec.value;
    return true;
}

#ifdef STM32F103xB
static bool allowed(void)
{
    return !hw_trip() && hw_off_confirmed() && (GPIOC->IDR&BIT(13)) && !(GPIOC->IDR&BIT(14));
}
static bool finished(void)
{
    /* All outputs are inhibited before writing. A stalled controller is
     * bounded by the independent watchdog, which is never fed here. */
    while (FLASH->SR&FLASH_SR_BSY) {}
    uint32_t sr=FLASH->SR;
    FLASH->CR=0;
    FLASH->SR=FLASH_SR_EOP|FLASH_SR_PGERR|FLASH_SR_WRPRTERR;
    return (sr&(FLASH_SR_PGERR|FLASH_SR_WRPRTERR|FLASH_SR_EOP))==FLASH_SR_EOP && allowed();
}
static bool write_record(unsigned pos,bool erase,const uint16_t *words)
{
    if (pos+WORDS>2*PAGE || (erase && pos%PAGE) || !allowed() ||
        !(RCC->CR&RCC_CR_HSIRDY) || (FLASH->SR&FLASH_SR_BSY) ||
        *(volatile uint16_t *)0x1ffff7e0u!=128) return false;
    if (FLASH->CR&FLASH_CR_LOCK) {
        FLASH->KEYR=0x45670123u;
        FLASH->KEYR=0xcdef89abu;
    }
    if (FLASH->CR&FLASH_CR_LOCK) return false;
    FLASH->SR=FLASH_SR_EOP|FLASH_SR_PGERR|FLASH_SR_WRPRTERR;
    bool ok=allowed();
    if (ok && erase) {
        FLASH->CR=FLASH_CR_PER;
        FLASH->AR=(uint32_t)&STORAGE[pos];
        FLASH->CR|=FLASH_CR_STRT;
        ok=finished();
    }
    for (unsigned i=0;ok && i<WORDS;i++) {
        if (STORAGE[pos+i]!=0xffff || !allowed()) { ok=false; break; }
        if (words[i]==0xffff) continue;
        FLASH->CR=FLASH_CR_PG;
        STORAGE[pos+i]=words[i];
        ok=finished() && STORAGE[pos+i]==words[i];
    }
    FLASH->CR=FLASH_CR_LOCK;
    return ok;
}
#else
static bool write_record(unsigned pos,bool erase,const uint16_t *words)
{
    if (erase) memset(STORAGE+pos,255,PAGE*2);
    for (unsigned i=0;i<WORDS;i++) {
        if (!boot_test_budget) return false;
        if (boot_test_budget>0) --boot_test_budget;
        STORAGE[pos+i]&=words[i];
    }
    return true;
}
#endif
bool boot_save(BootLight v)
{
    if (!boot_valid(v)) return false;
    Record prev={0};
    int last=latest(&prev);
    if (last>=0 && !memcmp(&prev.value,&v,sizeof v)) return true;
    unsigned slot=(unsigned)(last+1)%(2*SLOTS);
    /* Never erase the only good copy. Skip incomplete slots on its page. */
    while (slot%SLOTS && !blank(slot)) slot=(slot+1)%(2*SLOTS);
    Record rec={.sequence=prev.sequence+1,.format=1,.value=v,.commit=MARK,
                .reserved={0xffff,0xffff,0xffff}};
    rec.crc=jf2_crc32(&rec,offsetof(Record,crc),0);
    uint16_t words[WORDS];
    memcpy(words,&rec,sizeof rec);
    BootLight check;
    return write_record(offset(slot),!blank(slot),words) &&
           boot_load(&check) && !memcmp(&check,&v,sizeof v);
}

void boot_frame(BootLight v,uint32_t ms)
{
    static const uint8_t pulse[]={255,254,253,250,246,241,236,229,221,213,204,194,184,174,163,151,140,129,118,107,96,86,76,67,59,52,45,39,34,30,28,26,26,26,28,30,34,39,45,52,59,67,76,86,96,107,118,129,140,151,163,174,184,194,204,213,221,229,236,241,246,250,253,254};
    /* Same cycle frequency as Studio. Phase advances from left to right. */
    unsigned phase=(unsigned)(((uint64_t)ms*(120+8*v.speed)*64)/1000000u)&63;
    for (unsigned x=0;x<24;x++) {
        unsigned k=(phase+64-(v.mode==3?(x*64+12)/24:0))&63;
        unsigned gain=v.brightness*(v.mode==1?255:pulse[k]);
        for (unsigned row=0;row<2;row++) {
            int clip=rc_clip(row,x);
            hw_led((unsigned)rc_led((unsigned)clip),(v.r*gain+12750)/25500,
                   (v.g*gain+12750)/25500,(v.b*gain+12750)/25500);
        }
    }
}
