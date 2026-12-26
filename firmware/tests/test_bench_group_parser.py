from pathlib import Path
r=Path(__file__).resolve().parent;s=(r.parent/'src/main.cpp').read_text(encoding='utf-8')
a=s.index('static void cmdLine(char *raw) {')+len('static void cmdLine(char *raw) {');tokenizer=s[a:s.index('  glove::markCommand();',a)]
a=s.index('    if(n>=2&&!strcasecmp(t[1],"GROUP"))');branch=s[a:s.index('  // ---- 全局 ----',a)].rsplit('\n  }',1)[0]
prefix=r'''
#include <stdint.h>
#include "../src/finger_layout.h"
#include <assert.h>
#include <stdlib.h>
#include <string.h>
#include <stdio.h>
#include <stdarg.h>
#include <string>
#define strcasecmp _stricmp
int calls=0,stops=0,errors=0;uint8_t savedMask=0;uint16_t savedPos[5],savedSpeed=0;
bool expire=false;std::string ack;
namespace scs{enum class Family{SCS,STS};struct P{Family family=Family::SCS;int range=1023;}pf;const P&profile(){return pf;}}
namespace glove{void safe(){++stops;}void benchTick(){}uint16_t benchActualSpeed(){return savedSpeed;}bool armed(){return !expire;}bool benchActive(){return !expire;}bool benchMove(int id,int pos,int speed){++calls;savedPos[id-1]=pos;savedSpeed=speed;return true;}const char*benchFailure(){return "none";}bool benchGroup(uint8_t mask,const uint16_t pos[5],uint16_t speed){++calls;savedMask=mask;memcpy(savedPos,pos,sizeof savedPos);savedSpeed=speed;return true;}}
int bitcount(uint8_t m){int n=0;for(;m;m>>=1)n+=m&1;return n;}
void errf(const char*,...){++errors;}void okf(const char*f,...){char b[256];va_list a;va_start(a,f);vsnprintf(b,sizeof(b),f,a);va_end(a);ack=b;}
void parser(char*raw){
'''
tests=r'''
}
void input(const char*text){char raw[512];strncpy(raw,text,511);raw[511]=0;parser(raw);}
void rejected(const char*text){int old=calls,oldErrors=errors;input(text);assert(calls==old&&errors>oldErrors);}
int main(){
input("BENCH GROUP 0x1F 100 200 300 400 500 1000");assert(calls==1&&savedMask==31&&savedSpeed==1000&&savedPos[4]==500);
assert(ack.find("armed=1 bench_active=1 actual_speed=1000")!=std::string::npos);
input("  BENCH   GROUP  0x1f   100  200  300  400  500   1000   ");assert(calls==2);
input("\tBENCH\tGROUP\t0x05\t100\t200\t300\t400\t500\t50\t");assert(calls==3&&savedMask==5&&savedSpeed==50);
rejected("BENCH GROUP 0x1f 100 200 300 400 500");
rejected("BENCH GROUP 0x1f 100 200 300 400 500 1000 extra");
rejected("BENCH GROUP 0x1f 100 200 300 400 500 1000 x1 x2 x3 x4 x5 x6 x7");
rejected("BENCH GROUP 0 100 200 300 400 500 1000");
rejected("BENCH GROUP 0x40 100 200 300 400 500 1000");
rejected("BENCH GROUP 0x1f 100 200 300 400 1024 1000");
rejected("BENCH GROUP 0x1f 100 200 300 400 junk 1000");
rejected("BENCH GROUP 0x1f 100 200 300 400 500 1001");
rejected("BENCH GROUP 0x3f 100 200 300 400 500 1000");
rejected("BENCH MOVE 6 600 1000");
int old=calls;input(" \t  ");assert(calls==old);
input("BENCH MOVE 4 600 1000");assert(ack.find("BENCH MOVE id=4 pos=600 speed=1000 readback=1 cutoff_ms=1200 actual_speed=1000")!=std::string::npos);
expire=true;ack.clear();int oldErrors=errors;input("BENCH GROUP 0x1F 100 200 300 400 500 1000");assert(errors>oldErrors&&ack.empty());
puts("actual cmdLine tokenization+GROUP PASS: raw9tokens, tabs/spaces, missing/extra/17overflow, invalidmask/target/speed");
}
'''
(r/'bench_group_parser_generated.cpp').write_text(prefix+tokenizer+'\nif(!strcasecmp(t[0],"BENCH")){\n'+branch+'\n}\n'+tests,encoding='utf-8')
