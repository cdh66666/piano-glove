from pathlib import Path
r=Path(__file__).resolve().parent
s=(r.parent/'src/glove.cpp').read_text(encoding='utf-8')
func=s[s.index('bool mountActive()'):s.index('bool setMap(')]
safe=s[s.index('void safe()'):s.index('bool motionCalibrationSupported()')]
invalid=s[s.index('void invalidateCalibration()'):s.index('void calClear()')]
vars=s[s.index('bool g_mountActive='):s.index('const char *g_mountReason=')]+s[s.index('const char *g_mountReason='):s.index('const char *g_mountReason=')+len('const char *g_mountReason="none";')]
prefix=r"""
#include "../src/profile_limits.h"
#include <stdint.h>
#include <stdio.h>
#include <assert.h>
#include <string.h>
#include <stdlib.h>
#include <string>
uint32_t now=0;uint32_t millis(){return now;}
bool g_benchActive=false,g_armed=true,g_calibrated=true,g_sweep=false,g_rate=false,g_rateSent=false,g_demo=false,g_auto=false;uint32_t g_benchDeadline=0;
#include "../src/finger_layout.h"
using glove::SLOT_COUNT;using glove::ALL_MASK;
struct Slot{bool valid=true;}g_slot[5];int saves=0;void save(){++saves;}
std::string output;struct SerialMock{void println(const char*s){output+=s;}}Serial;
namespace scs {enum class Family{STS,SCS};struct Profile{Family family=Family::SCS;bool probed=true;int range=1023;}pf;const Profile&profile(){return pf;}bool checkedBenchSpeed(uint8_t,uint16_t speed,uint16_t &raw){raw=speed;return true;}int lastError(){return 0;}int posTol(){return pf.family==Family::SCS?6:24;}
struct Feedback{bool ok=true;int pos=100;};
int goals[5],pos[5];uint8_t payloads[5][7];bool torque[5];int motionWrites=0,offCalls=0;int offline=-1,badLimit=-1,mixedModel=-1;bool badReadback=false;
bool setTorque(uint8_t id,bool on){torque[id-1]=on;if(!on)++offCalls;return true;}
bool readRegs(uint8_t id,uint8_t a,uint8_t n,uint8_t*d){if(id==offline)return false;memset(d,0,n);if(a==3){d[0]=id==mixedModel?6:5;d[1]=4;}if(a==9){if(pf.family==Family::SCS){d[0]=0;d[1]=20;d[2]=id==badLimit?1:3;d[3]=id==badLimit?244:235;}else{d[2]=255;d[3]=15;}}if(a==40)*d=torque[id-1];if(a==41||a==42){memcpy(d,payloads[id-1],n);if(badReadback)d[1]^=1;}return true;}
bool readFeedback(uint8_t id,Feedback&fb){if(id==offline)return false;fb.pos=pos[id-1];return true;}
bool writeRegs(uint8_t id,uint8_t addr,const uint8_t*d,uint8_t n){bool big=pf.family==Family::SCS;assert(addr==(big?42:41)&&n==(big?6:7));int p=servoWord(d+(big?0:1),big);assert(p==(big?512:2048));++motionWrites;goals[id-1]=p;memcpy(payloads[id-1],d,n);torque[id-1]=true;return true;}}

void torqueAll(bool on){for(int i=1;i<=5;i++)scs::setTorque(i,on);}
void safe();void invalidateCalibration();void benchTick(){}
"""
tests=r"""
void reset(){now=0;g_mountActive=false;g_mountReady=0;g_mountReason="none";g_armed=g_calibrated=true;g_benchActive=g_sweep=g_rate=g_auto=g_demo=false;saves=0;scs::pf={};scs::offline=scs::badLimit=scs::mixedModel=-1;scs::badReadback=false;scs::motionWrites=scs::offCalls=0;for(int i=0;i<5;i++){g_slot[i].valid=true;scs::pos[i]=100;scs::torque[i]=true;}output.clear();}
void off(){assert(!g_mountActive&&!g_armed);for(bool x:scs::torque)assert(!x);}
int main(){
reset();g_calibrated=false;for(auto &sl:g_slot)sl.valid=false;assert(mountStart());assert(g_mountActive&&!g_armed&&!g_calibrated&&saves==1&&scs::motionWrites==5&&g_mountReady==0);for(auto &sl:g_slot)assert(!sl.valid);
for(int i=0;i<5;i++)scs::pos[i]=512;for(int i=0;i<5;i++){now+=20;mountTick();}assert(mountReadyMask()==31&&g_mountArrivalDeadline==0);int writes=scs::motionWrites,saveCount=saves;now=2000;assert(mountKeep());now=4000;mountTick();assert(g_mountActive&&scs::motionWrites==writes&&saves==saveCount);now=5000;mountTick();off();assert(output.find("watchdog")!=std::string::npos);assert(!mountKeep());assert(scs::motionWrites==writes);
reset();scs::offline=4;assert(!mountStart());off();assert(scs::motionWrites==0&&saves==0);
reset();scs::badLimit=5;assert(!mountStart());off();assert(scs::motionWrites==0&&saves==0);
reset();scs::mixedModel=5;assert(!mountStart());off();assert(scs::motionWrites==0);
reset();scs::badReadback=true;assert(!mountStart());off();assert(saves==1&&scs::motionWrites==1);
reset();assert(mountStart());now=2500;assert(mountKeep());now=4000;mountTick();off();assert(!strcmp(mountReason(),"arrival_timeout"));
reset();assert(mountStart());scs::pos[0]=1004;now=20;mountTick();off();assert(!strcmp(mountReason(),"feedback_hardware_outside"));
reset();assert(mountStart());scs::offline=1;now=20;mountTick();off();
reset();assert(mountStart());assert(mountStop());off();assert(!strcmp(mountReason(),"stopped"));assert(scs::motionWrites==5);
reset();assert(mountStart());scs::offline=1;assert(!mountStop());off();assert(!strcmp(mountReason(),"release_unverified"));
reset();scs::pf.family=scs::Family::STS;assert(!mountStart());off();assert(scs::motionWrites==0&&saves==0);
reset();scs::pf.family=scs::Family::STS;scs::pf.range=4095;assert(mountStart()&&mountTarget()==2048&&mountSpeed()==800&&scs::motionWrites==5);for(int i=0;i<5;i++)scs::pos[i]=2048;for(int i=0;i<5;i++){now+=20;mountTick();}assert(mountReadyMask()==31);assert(mountStop());off();
puts("MOUNT actual helpers PASS: oldcal independence, five preflights,512 goals, persistentinvalidate, feedbackready,3000ms watchdog,4000ms arrival, KEEPnoEEPROM, failure/STOPSAFE noresume");}
"""
(r/'mount_midpoint_generated.cpp').write_text(prefix+vars+'\n'+safe+invalid+func+tests,encoding='utf-8')
