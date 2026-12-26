"""Generate a native C++ test of the actual ARM/RATE/SAFE path and serial parser.
Pass --compare-index before staging to also reproduce r35's out-of-range failure.
No hardware, serial device, webserver or NVS is used.
"""
from pathlib import Path
import subprocess
import sys

r = Path(__file__).resolve().parent
src = r.parent / 'src'
s = (src / 'glove.cpp').read_text(encoding='utf-8')
main = (src / 'main.cpp').read_text(encoding='utf-8')
header = (src / 'glove.h').read_text(encoding='utf-8')

def region(text,a,b):
    start=text.index(a)
    return text[start:text.index(b,start)]

prefix=r"""
#include <stdint.h>
#include <stdlib.h>
#include <assert.h>
#include <stdio.h>
#include <stdarg.h>
#include <string>
#include <string.h>
#include <vector>
#include "../src/cal_circle.h"
#include "../src/finger_layout.h"
#include "../src/library_targets.h"
#include "../src/profile_limits.h"
#ifdef _WIN32
#define strcasecmp _stricmp
#else
#include <strings.h>
#endif
uint32_t tm=0;uint32_t micros(){return tm;}uint32_t millis(){return tm/1000;}
void delay(int n){tm+=n*1000;}
int off=0;std::string last;
struct Printer{
 void printf(const char* f,...){char b[500];va_list a;va_start(a,f);vsnprintf(b,sizeof(b),f,a);va_end(a);last=b;}
 void println(const char*f){last=f;}
}Serial;
namespace scs{
enum class Family{STS,SCS,UNKNOWN};
struct Profile{Family family=Family::STS;int range=4095;bool probed=true;}pf;
const Profile&profile(){return pf;}int posTol(){return pf.range/164;}
struct SyncItem{uint8_t id;uint16_t pos,speed;uint8_t acc;};
struct Feedback{bool ok=true;int pos=0,speed=0,load=0,voltage=52,temp=25,moving=0;};
const int REG_TORQUE_EN=40;
int goal[5],pos[5],velocity[5],accel[5],readMode=0,writes=0;
int mn=20,mx=880,error=0,rebound=0,load=0,temp=25,voltage=52;
bool on[5],noAck=false,brokenOff=false,badReadback=false,instant=true,config=true,autoEnable=true;
bool moving=false,heatAfterWrite=false;
std::vector<SyncItem> history;
int lastError(){return error;}
void setWord(uint8_t* p,int v){p[0]=pf.family==Family::SCS?v>>8:v;p[1]=pf.family==Family::SCS?v:v>>8;}
bool readRegs(int id,int addr,int n,uint8_t *out){
 int i=id-1;memset(out,0,n);
 if(addr==8){out[0]=1;if(n==5){setWord(out+1,mn);setWord(out+3,mx);}return true;}
 if(addr==9){setWord(out,mn);setWord(out+2,mx);return true;}
 if(addr!=40)return false;
 out[0]=on[i];if(n>=4)setWord(out+2,goal[i]);if(n>=8)setWord(out+6,velocity[i]+int(badReadback));return true;
}
bool setTorque(int id,bool active){
 int i=id-1;
 if(!active){off++;if(brokenOff)return false;if(on[i])pos[i]+=rebound;}
 on[i]=active;return true;
}
bool readFeedback(int id,Feedback&f){
 f.ok=readMode!=1;f.pos=pos[id-1];f.temp=heatAfterWrite&&writes?65:temp;f.voltage=voltage;f.load=load;
 f.speed=moving?30:0;f.moving=moving;return f.ok;
}
bool checkedNativePositionSpeed(int,uint16_t&){return false;}
bool checkedBenchSpeed(int,int speed,uint16_t& raw,uint16_t*actual){
 if(!config||speed<=0)return false;
 raw=speed;*actual=speed;return true;
}
bool moveTo(uint8_t id,uint16_t p,uint16_t speed,uint8_t acc){
 int i=id-1;history.push_back({id,p,speed,acc});++writes;
 assert(p>=mn&&p<=mx);goal[i]=p;velocity[i]=speed;accel[i]=acc;
 if(instant)pos[i]=p;if(autoEnable)on[i]=true;return !noAck;
}
void syncMove(SyncItem*p,int n){for(int i=0;i<n;i++)moveTo(p[i].id,p[i].pos,p[i].speed,p[i].acc);}
void drain(int){}int positionReadBudget(int n){return n*20;}
void syncReadPos(uint8_t*ids,int n,uint16_t*out,int){
 for(int i=0;i<n;i++)out[i]=readMode==1?65535:readMode==2?950:pos[ids[i]-1];tm+=20000;
}
}
namespace glove {
bool g_armed=false,g_calibrated=true,g_demo=false,g_auto=false,g_sweep=false;
bool g_mountActive=false,g_benchActive=false;
uint32_t g_mountDeadline=0,g_mountArrivalDeadline=0,g_benchDeadline=0;
uint8_t g_mountReady=0;const char*g_mountReason="none";
uint16_t g_speed=1200;uint8_t g_acc=30;
int calInvalidSlot(){return -1;}
"""
def build(txt):
    return (prefix+region(header,'enum Dir','void    begin()')+
            'Slot g_slot[5];\n'+region(header,'struct ArmCheck','bool benchActive()')+
            region(txt,'bool     g_rate ','// ---- DEMO ----')+
            region(txt,'uint16_t pressEnd(','// 把静止位对齐')+
            region(txt,'int slotOfId(', 'uint8_t onlineMask()')+
            region(txt,'bool refresh(int s)','bool benchActive()')+
            region(txt,'bool liftFeedbackOk(' if 'bool liftFeedbackOk(' in txt else 'void rateTick()','void demoTick(')+
            region(txt,'static bool startRateMotion(' if 'static bool startRateMotion(' in txt else 'bool rateStart(', 'bool demoActive()')+
            '\n}\nusing namespace glove;\n')

setup=r"""
void reset(){
 tm=0;off=0;last.clear();scs::pf={};scs::writes=scs::readMode=scs::load=scs::error=scs::rebound=0;
 scs::mn=20;scs::mx=880;scs::temp=25;scs::voltage=52;
 scs::instant=scs::autoEnable=scs::config=true;
 scs::moving=scs::heatAfterWrite=scs::noAck=scs::badReadback=scs::brokenOff=false;scs::history.clear();
 g_rate=false;g_armed=false;
 for(int i=0;i<5;++i){g_slot[i]={};g_slot[i].id=i+1;g_slot[i].valid=true;g_slot[i].lo=10;g_slot[i].hi=900;g_slot[i].standby=100;g_slot[i].dir=DIR_PRESS_MIN;scs::on[i]=false;scs::pos[i]=100;}
}
void realistic(int p=2135){
 reset();scs::mx=4095;auto&sl=g_slot[1];sl.lo=1717;sl.hi=2120;sl.standby=1717;sl.dir=DIR_PRESS_MAX;scs::pos[1]=p;
}
"""
if '--compare-index' in sys.argv:
    previous=subprocess.check_output(['git','show',':firmware/src/glove.cpp'],cwd=r).decode('utf-8')
    assert 'startRateMotion(' not in previous
    (r/'build').mkdir(exist_ok=True)
    prior=build(previous)+setup+r"""
int main(){realistic();assert(!rateStart(2,550,15,20,1)&&!g_armed&&!scs::writes);
 puts("r35 RATE rejected ID2 feedback 2135 vs calibrated 1717..2120 (no position written)");}
"""
    (r/'build/r35_generated.cpp').write_text(prior.replace('../src/','../../src/'),encoding='utf-8')

parser=r"""
std::string reply;
void errf(const char*fmt,...){char buf[512];va_list ap;va_start(ap,fmt);vsnprintf(buf,sizeof(buf),fmt,ap);va_end(ap);reply=std::string("ERR ")+buf;}
void okf(const char*fmt,...){char buf[512];va_list ap;va_start(ap,fmt);vsnprintf(buf,sizeof(buf),fmt,ap);va_end(ap);reply=std::string("OK ")+buf;}
"""
parser+=region(main,'static uint8_t parseMask(','static void cmdSweep(')
parser+='void command(std::initializer_list<const char*> t0){auto t=t0.begin();int n=(int)t0.size();const char *v=t[0];\n'
parser+=region(main,'  if (strcmp(v, "RATE") == 0)', '  if (strcmp(v, "ARM") == 0)')+'}\n'
tests=r"""
void finish(){for(int i=0;i<50&&g_rate;i++){tm+=10000;rateTick();}assert(!g_rate&&!g_armed);}
void failed(){assert(!g_rate&&!g_armed&&g_rateDone==0&&g_rateLost==1);command({"RATE"});assert(reply.find("valid=0")!=std::string::npos);}
int main(){
 reset();assert(rateStart(31,0,30,100,3));assert(g_ratePhase==2);for(int i=0;i<5;++i)assert(g_ratePress[i]==20&&g_rateRest[i]==100);
 rateTick();rateTick();assert(g_rateHalfN==0&&g_rateDone==0&&g_ratePhase==0);
 for(int i=0;i<12;++i)rateTick();assert(!g_rate&&!g_armed&&g_rateDone==3&&g_rateHalfN==6);assert(last.find("valid=1")!=std::string::npos);
 reset();assert(rateStart(31,0,30,25,3));for(int i=0;i<5;++i)assert(g_ratePress[i]==80);rateTick();scs::readMode=2;rateTick();assert(!g_rate&&!g_armed&&g_rateDone==0&&g_rateLost==1);assert(last.find("feedback_outside_range")!=std::string::npos);
 reset();assert(rateStart(31,0,30,50,3));rateTick();scs::readMode=1;tm+=800000;rateTick();assert(!g_rate&&!g_armed&&g_rateDone==0&&g_rateLost==1);assert(last.find("valid=0")!=std::string::npos);
 reset();assert(rateStart(31,0,30,50,3));int before=scs::writes;rateStop();assert(scs::writes==before&&!g_armed&&!g_rate);
 realistic();assert(rateStart(2,550,15,20,1));assert(scs::history[0].pos==2120&&scs::history[0].speed==600);
 finish();assert(g_rateDone==1&&g_rateHalfN==2&&!g_rateLost);assert(g_speed==1200&&g_acc==30);
 for(auto v:scs::history)assert(v.id==2&&v.pos>=1717&&v.pos<=2120);
 assert(scs::history.back().speed==550&&scs::history.back().acc==15);
 realistic();scs::rebound=90;command({"RATE","HOME","2"});assert(reply=="OK RATE_HOME_START id=2");
 command({"RATE"});assert(reply.find("active=1 done=0/1")!=std::string::npos&&reply.find("valid=0")!=std::string::npos);
 finish();command({"RATE"});puts(reply.c_str());assert(reply.find("active=0 done=1/1")!=std::string::npos&&reply.find("valid=1")!=std::string::npos&&reply.find("mode=HOME id=2 pos=1717 after=1807")!=std::string::npos);
 int prev=2135;for(auto v:scs::history){assert(v.id==2&&v.pos<=prev&&v.pos>=1717&&v.speed==600);prev=v.pos;}
 for(bool on:scs::on)assert(!on);
 assert(scs::writes==4);assert(!g_rateHalfN);
 for(int p:{1656,2181}){realistic(p);assert(!rateHome(2)&&!scs::writes&&!g_armed);}
 for(int p:{1657,2180}){realistic(p);assert(rateHome(2));finish();}
 realistic(2135);scs::mx=2120;assert(!rateHome(2)&&!scs::writes);
 realistic();scs::config=false;assert(!rateHome(2)&&!scs::writes);
 realistic();scs::pf.probed=false;assert(!rateHome(2)&&!scs::writes);
 realistic();g_slot[1].lo=2200;assert(!rateHome(2)&&!scs::writes);
 realistic();assert(!rateStart(3,550,15,20,1)&&!scs::writes);
 realistic();assert(rateHome(2));rateTick();scs::pos[1]=2200;rateTick();failed();
 realistic();assert(rateHome(2));rateTick();scs::readMode=1;rateTick();failed();
 realistic();assert(rateHome(2));rateTick();scs::load=1000;rateTick();failed();
 realistic();scs::temp=65;assert(!rateHome(2)&&!scs::writes);
 realistic();scs::heatAfterWrite=true;assert(!rateHome(2)&&scs::writes==1&&!scs::on[1]);
 realistic();scs::badReadback=true;assert(!rateHome(2)&&!scs::on[1]);
 realistic();scs::voltage=39;assert(!rateHome(2)&&!scs::writes);
 realistic();scs::noAck=true;assert(!rateHome(2)&&!g_armed);
 realistic();assert(rateHome(2));scs::badReadback=true;rateTick();failed();
 realistic();assert(rateHome(2));rateTick();before=scs::writes;safe();rateTick();assert(!g_armed&&!g_rate&&before==scs::writes);
 realistic();assert(rateHome(2));scs::brokenOff=true;finish();failed();
 realistic(1860);assert(rateHome(2));scs::instant=false;rateTick();tm+=600000;scs::pos[1]=1730;scs::load=136;rateTick();rateTick();assert(!g_rate&&rateDone()==1&&rateHomeAt()==1730);
 realistic();assert(rateHome(2));scs::instant=false;rateTick();tm+=60000;rateTick();tm+=5000;rateTick();failed();
 realistic();assert(rateHome(2));scs::instant=false;rateTick();scs::moving=true;tm+=800000;rateTick();failed();
 realistic(1717);g_slot[1].hi=2604;assert(rateStart(2,550,15,100,1));rateTick();rateTick();rateTick();assert(g_ratePhase==0);
 scs::instant=false;scs::moving=true;rateTick();for(int i=1;i<=4;i++){tm+=410000;scs::pos[1]=1717+220*i;rateTick();assert(g_rate);}assert(g_rateHalfN==1&&g_rateHalfUs==1640000);rateStop();
 realistic(1657);g_slot[1].dir=DIR_PRESS_MIN;g_slot[1].standby=2120;assert(rateHome(2));finish();assert(rateHomeAt()==2120);
 reset();scs::pf.family=scs::Family::SCS;scs::pf.range=1023;scs::pos[0]=260;assert(rateHome(1));finish();assert(rateHomeAt()==100&&scs::velocity[0]==150);
 for(auto id:{"0","6","2x","-3","1.0","01",""}){reset();command({"RATE","HOME",id});assert(reply=="ERR RATE HOME usage_id_1_to_5"&&!scs::writes);}
 puts("PASS r36 RATE + HOME: bounded approach, interlocks, feedback, stall, timeout, recovery and release");
}
"""
(r/'rate_feedback_generated.cpp').write_text(build(s)+setup+parser+tests,encoding='utf-8')
