"""Execute actual C++ software scheduling, start and feedback paths with fake I/O.

Never opens serial/hardware. Stalled and lagging but hardware-valid positions
must not change canonical song time; real faults retain their stop behavior.
"""
from pathlib import Path
import os
import shutil
import subprocess
import sys

root = Path(__file__).resolve().parent
source = (root.parent / 'src/device_library.cpp').read_text(encoding='utf-8')
transition = source[source.index('static int poseTransition('):source.index('static bool startPlay(')]
starts = source[source.index('static bool startPlay('):source.index('static bool peekScoreEvent(')]
scheduler = source[source.index('static bool peekScoreEvent('):source.index('static void response(')]
service = source[source.index('static void serviceMotion(){'):source.index('const char *ssid()')]
phase_ready = source[source.index('static bool patternPreparationReady(){'):source.index('static String state(){')]
tempo_change = source[source.index('static bool changeTempo('):source.index('// Software targets')]
cpp = root / 'library_score_clock_generated.cpp'
exe = root / 'library_score_clock_generated.exe'
cpp.write_text(r'''
#include "../src/library_pattern.h"
#include "../src/library_score_clock.h"
#include "../src/library_targets.h"
#include "../src/library_controller.h"
#include "../src/score_format.h"
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <stdarg.h>
#include <vector>
#include <string>
#include <fstream>
#include <algorithm>
using std::min;using std::max;
uint32_t now=0;uint32_t millis(){return now;}
struct Write{uint32_t at;uint8_t ids;uint16_t targets[5]={},speed[5]={};uint8_t acc[5]={};};
std::vector<Write>writes;
namespace scs{
enum class Family{STS,SCS};struct Profile{Family family=Family::STS;uint16_t range=4095;}pf;const Profile&profile(){return pf;}
struct SyncItem{uint8_t id;uint16_t pos,speed;uint8_t acc;};
struct Feedback{bool ok=true;uint8_t voltage=50,temp=25;int16_t current=0;};
int busError=0,readCount=5;bool healthOk=true;uint8_t healthVoltage=50,healthTemp=25;uint16_t samples[5]={};int16_t sampleSpeed[5]={};uint8_t sampleMoving[5]={};
int lastError(){return busError;}int positionReadBudget(int){return 20;}
int syncReadPos(const uint8_t*ids,int n,uint16_t*out,int,int16_t*velocity=nullptr,uint8_t*moving=nullptr){assert(n==5);for(int i=0;i<n;++i)assert(ids[i]==i+1);for(int s=0;s<5;++s){out[s]=samples[s];if(velocity)velocity[s]=sampleSpeed[s];if(moving)moving[s]=sampleMoving[s];}return readCount;}
bool readFeedback(int id,Feedback&fb){assert(id>=1&&id<=5);fb.ok=healthOk;fb.voltage=healthVoltage;fb.temp=healthTemp;return healthOk;}
void syncMove(const SyncItem*items,int n,bool){Write w{};w.at=now;for(int i=0;i<n;++i){int s=items[i].id-1;assert(s>=0&&s<5);w.ids|=1<<s;w.targets[s]=items[i].pos;w.speed[s]=items[i].speed;w.acc[s]=items[i].acc;}writes.push_back(w);}
}
namespace glove{bool isArmed=true;enum Dir{DIR_PRESS_MAX,DIR_PRESS_MIN};struct Slot{Dir dir=DIR_PRESS_MIN;uint8_t id=0;int lo=500,hi=900,last=1300;}slots[5];Slot&slot(int s){return slots[s];}bool armed(){return isArmed;}void safe(){isArmed=false;}}
bool running=true,training=false,initializing=false,nextReady=false,patternRunning=false,ready=true,resistanceSupported=true;
uint8_t positionValidMask=31,hold=50,requestedHold=50,enabledMask=31,healthValidMask=0,movingMask=0,feedbackSlot=0,patternChangedMask=0;
uint8_t amp=100,mask=0,positionsReady=0;
uint16_t tempo=100,poseTargets[5]={},speeds[5]={},hardwareMinimum[5]={},hardwareMaximum[5]={};int16_t poseFrom[5]={},actual[5]={},currentRaw[5]={};
int16_t actualSpeed[5]={};uint8_t actualMoving[5]={255,255,255,255,255};
uint16_t phaseDeadband[5]={6,6,6,6,6};
uint8_t volts[5]={},temps[5]={};uint32_t positionSampleMs[5]={},healthSampleMs[5]={},axisPoseAt[5]={};
uint32_t endTimes[5]={},index=0,count=0,duration=0,previousEvent=0,playedEventCount=0,candidateEventCount=0;
uint32_t started=0,keepAt=0,positionsAt=0,feedbackAt=0,poseAt=0,lastPoseMs=0;
bool boundaryPending=false,boundaryReleaseStarted=false;
uint32_t boundaryAt=0,lastScoreBoundary=0,candidateEnds[5]={};
uint8_t candidateMask=0,boundaryRepeatMask=0,boundaryReleaseMask=0;
uint8_t repeatLiftMask=0,candidateLiftMask=0;
libraryclock::WallClock scoreClock;pgl::Event nextEvent;librarypattern::Sequence patternSequence;
struct Reader{std::vector<pgl::Event>events;size_t at=0;void reset(){at=0;}bool event(uint32_t,pgl::Event&out){if(at>=events.size())return false;out=events[at++];return true;}}playReader;
struct File{bool seek(int){return true;}void close(){}}playing;
std::string stopped,failure,owner,controller;int currentSlot=1;bool outputOk=true;uint32_t fileDuration=0;std::vector<uint16_t>armingSpeeds;int preparedMask=-1;
struct SerialMock{std::vector<std::string>lines;void printf(const char*format,...){char line[512];va_list args;va_start(args,format);vsnprintf(line,sizeof(line),format,args);va_end(args);lines.push_back(line);}}Serial;
std::string String(const char*value){return value;}std::string String(int value){return std::to_string(value);}std::string String(unsigned value){return std::to_string(value);}
void emitUsbDiagnostic(const std::string&line){Serial.lines.push_back(line+"\n");}
void stop(const char*reason){running=false;initializing=false;glove::safe();stopped=reason;}
int target(int s,bool pressed,uint8_t amplitude){const auto&slot=glove::slot(s);return librarytargets::softwareTarget(s,scs::pf.family==scs::Family::SCS,slot.lo,slot.hi,hardwareMinimum[s],hardwareMaximum[s],pressed,amplitude,slot.dir==glove::DIR_PRESS_MAX);}
bool applyOutput(int){if(!outputOk){stop("hold_limit_write_readback_failed");return false;}return true;}
bool motionOwnerMatches(const char*){return true;}std::string requestController(const char*){return "page";}
bool validSlot(int s){return s>=1&&s<=100;}
bool openScore(int,File&,uint8_t*h){memset(h,0,128);pgl::put32(h+8,playReader.events.size());pgl::put32(h+12,fileDuration);return true;}
bool prepare(int selected=0,int amplitude=100){
 preparedMask=selected;glove::isArmed=true;for(int s=0;s<5;++s){hardwareMinimum[s]=0;hardwareMaximum[s]=scs::pf.range;actual[s]=scs::samples[s];poseTargets[s]=target(s,bool(selected&(1<<s)),amplitude);speeds[s]=scs::pf.family==scs::Family::SCS?1000:0;phaseDeadband[s]=scs::pf.family==scs::Family::SCS?35:6;armingSpeeds.push_back(scs::pf.family==scs::Family::STS?0:1200);}
 return true;
}
static void tickScoreTimeline();
''' + transition + starts + scheduler + phase_ready + tempo_change + service + r'''
void reset(const std::vector<pgl::Event>&events,int rate,uint32_t end){
 now=0;running=true;training=initializing=nextReady=patternRunning=false;glove::isArmed=true;mask=0;positionsReady=0;positionValidMask=31;hold=50;enabledMask=31;healthValidMask=0;outputOk=true;resistanceSupported=true;
 index=previousEvent=playedEventCount=candidateEventCount=0;count=events.size();duration=fileDuration=end;tempo=rate;
 boundaryPending=boundaryReleaseStarted=false;repeatLiftMask=candidateLiftMask=0;lastScoreBoundary=0;memset(endTimes,0,sizeof(endTimes));
 scs::busError=0;scs::readCount=5;scs::healthOk=true;scs::healthVoltage=50;scs::healthTemp=25;
 for(int s=0;s<5;++s){glove::slots[s].id=s+1;glove::slots[s].dir=glove::DIR_PRESS_MIN;glove::slots[s].lo=500;glove::slots[s].hi=900;hardwareMinimum[s]=0;hardwareMaximum[s]=scs::pf.range;poseFrom[s]=actual[s]=scs::samples[s]=1000;poseTargets[s]=target(s,false,100);speeds[s]=scs::pf.family==scs::Family::SCS?1000:0;phaseDeadband[s]=scs::pf.family==scs::Family::SCS?35:6;positionSampleMs[s]=healthSampleMs[s]=axisPoseAt[s]=0;actualSpeed[s]=0;actualMoving[s]=255;scs::sampleSpeed[s]=2400;scs::sampleMoving[s]=1;}
 playReader.events=events;playReader.at=0;stopped.clear();writes.clear();Serial.lines.clear();armingSpeeds.clear();preparedMask=-1;scoreClock.start(0);
 feedbackAt=positionsAt=poseAt=keepAt=started=0;feedbackSlot=movingMask=patternChangedMask=0;
}
void tick(uint32_t at){now=at;keepAt=now;serviceMotion();}
bool hasWrite(uint32_t at,int slot,int goal){for(const auto&w:writes)if(w.at==at&&(w.ids&(1<<slot))&&w.targets[slot]==goal)return true;return false;}
void nativeStopped(int residual){for(int s=0;s<5;++s){scs::samples[s]=poseTargets[s]-residual;scs::sampleSpeed[s]=0;scs::sampleMoving[s]=0;}}
int main(int argc,char**argv){
 libraryclock::WallClock c;c.start(100);assert(c.desired(110,100)==10);assert(c.desired(1710,1000)==16010);assert(!c.paused());
 c.start(0xfffffffeu);assert(c.desired(3,100)==5);c.start(0);assert(c.desired(1,50)==0);assert(c.desired(2,50)==1);assert(c.desired(2,50)==1);
 std::vector<pgl::Event>simple={{0,200,60,1,96,100},{200,200,64,2,96,100}};
 reset(simple,1000,400);tick(0);assert(playedEventCount==1&&mask==1);tick(20);
 assert(!scoreClock.paused()&&scoreClock.elapsed()==200&&mask==2&&playedEventCount==2);
 tick(40);assert(!running&&stopped=="completed"&&playedEventCount==2&&now==40);assert(actual[0]==1000&&actual[1]==1000);assert(Serial.lines.size()==1);
 assert(Serial.lines[0].find("\"arrival_checked\":false")!=std::string::npos);
 // Stalled positions beyond calibration + 15%, and even physically opposite
 // travel, cannot pause song time. A final release does not await arrival.
 reset({{0,4000,60,1,96,100}},100,4000);for(uint32_t t=0;t<=4000;t+=20)tick(t);
 assert(stopped=="completed"&&now==4000&&actual[0]==1000&&poseTargets[0]==900);
 reset(simple,100,400);tick(0);scs::samples[0]=1300;tick(220);assert(running&&playedEventCount==2);tick(400);assert(stopped=="completed");
 std::vector<pgl::Event>repeat={{0,200,60,1,96,100},{200,200,62,1,96,100},{200,200,65,3,96,100}};
 reset(repeat,100,400);tick(0);tick(159);assert(mask==1);tick(160);assert(boundaryReleaseStarted&&mask==0&&playedEventCount==1);tick(199);assert(mask==0);tick(200);assert(mask==5&&playedEventCount==3);assert(hasWrite(160,0,900)&&hasWrite(200,0,500));tick(400);assert(stopped=="completed");
 reset(repeat,1000,400);tick(0);tick(9);assert(mask==1);tick(10);assert(mask==0);tick(20);assert(mask==5);assert(hasWrite(10,0,900)&&hasWrite(20,0,500));tick(40);assert(stopped=="completed");
 // Same-finger taps with explicit gaps lift to the recorded endpoint;
 // different-finger releases use the same endpoint, and downstroke timing is unchanged.
 reset({{0,400,60,2,96,40},{1000,650,60,2,96,40}},100,2000);tick(0);tick(400);
 assert(mask==0&&repeatLiftMask==2&&hasWrite(400,1,900));tick(999);assert(mask==0);
 tick(1000);assert(mask==2&&repeatLiftMask==0&&hasWrite(1000,1,500));tick(1650);
 assert(hasWrite(1650,1,900));tick(2000);assert(stopped=="completed");
 reset({{0,650,60,2,96,40},{1000,650,64,3,96,40}},100,2000);tick(0);tick(650);
 assert(repeatLiftMask==0&&hasWrite(650,1,900));
 reset({{0,650,60,2,96,40},{1000,650,60,2,96,40}},100,2000);hardwareMaximum[1]=890;scs::samples[1]=actual[1]=700;tick(0);tick(650);
 assert(hasWrite(650,1,890));stop("stopped");assert(train(2,50,100,"usb"));assert(repeatLiftMask==0&&candidateLiftMask==0);
 reset({{0,200,60,1,96,100},{0,400,64,2,96,100},{200,200,62,1,96,100}},100,400);tick(0);tick(160);assert(mask==2&&poseTargets[1]==500);tick(200);assert(mask==3);tick(400);assert(stopped=="completed");
 // A reversed thumb takes its high press endpoint, including repeated notes.
 reset(repeat,100,400);glove::slots[0].dir=glove::DIR_PRESS_MAX;poseTargets[0]=500;
 tick(0);assert(hasWrite(0,0,900));tick(160);assert(hasWrite(160,0,500));tick(200);assert(hasWrite(200,0,900));
 tick(400);assert(stopped=="completed"&&hasWrite(400,0,500));
 // Missed pre-release has no fabricated same-tick UP/DOWN or tempo delay.
 reset(repeat,1000,400);tick(0);tick(25);assert(mask==5&&playedEventCount==3);assert(!hasWrite(25,0,900));tick(40);assert(stopped=="completed");
 // A global rest stays a real rest; subsequent onsets and tempo changes use
 // canonical source time rather than the timestamp of a late feedback frame.
 reset({{100,100,60,1,96,100},{500,100,64,2,96,100}},100,600);tick(0);assert(playedEventCount==0);tick(100);assert(mask==1);tick(200);assert(mask==0);now=300;assert(changeTempo(200,"usb"));tick(399);assert(playedEventCount==1);tick(400);assert(playedEventCount==2);tick(450);assert(stopped=="completed");
 reset(simple,100,400);tick(1000);assert(stopped=="completed"&&playedEventCount==2&&now==1000); // catch-up never stretches duration
 // Targets remain clipped to actual hardware limits, independent
 // of measured calibration excursion.
 reset(simple,100,400);hardwareMinimum[0]=550;hardwareMaximum[0]=850;scs::samples[0]=actual[0]=700;tick(0);assert(poseTargets[0]==550);tick(200);assert(poseTargets[0]==850);
 reset(simple,100,400);hardwareMinimum[0]=950;tick(0);assert(stopped=="working_target_invalid");
 // Arming prepares only the released pose. First musical downstroke is one
 // five-finger library-speed broadcast after arming, at the score clock origin.
 for(auto family:{scs::Family::STS,scs::Family::SCS}){
  scs::pf.family=family;scs::pf.range=family==scs::Family::STS?4095:1023;reset(simple,100,400);running=false;
  assert(startPlay(1,100,100,"usb"));assert(preparedMask==0);assert(writes.size()==1&&writes[0].ids==31&&armingSpeeds.size()==5);
  for(int s=0;s<5;++s){assert(writes[0].speed[s]==(family==scs::Family::STS?0:1000));assert(writes[0].acc[s]==0);assert(armingSpeeds[s]==(family==scs::Family::STS?0:1200));}assert(playedEventCount==1);
  assert(writes[0].targets[0]==500&&writes[0].targets[1]==900&&writes[0].targets[4]==900);
  for(int selected=0;selected<=31;++selected){
   reset(simple,100,400);running=false;assert(train(selected,100,75,"usb"));
   assert(writes.size()==1&&writes[0].ids==31);
   for(int s=0;s<5;++s)assert(writes[0].targets[s]==((selected&(1<<s))?600:900));
  }
  reset(simple,100,400);running=false;assert(!train(32,100,100,"usb"));assert(writes.empty()&&preparedMask==-1);
  reset(simple,100,400);running=false;assert(train(1,100,100,"usb"));assert(preparedMask==1);assert(writes.size()==1&&writes[0].ids==31);tick(20);assert(running); // calibration advisory in training
  reset(simple,100,400);running=false;assert(startPattern(2,1,100,100,100,"usb"));assert(writes.size()==1&&writes[0].ids==31&&!initializing&&mask==21);
 }
 scs::pf.family=scs::Family::STS;scs::pf.range=4095;
 // Genuine stop conditions remain live in the actual serviceMotion path.
 // One bad sample keeps playing; only a sustained fault stops.
 // Each sample needs its own 20 ms (position) or 100 ms (health) window; an idle pass clears the miss counters.
 // The score is long enough that it cannot complete before the longest fault window (25 x 20 ms).
 auto fresh=[&]{reset(simple,100,4000);running=false;serviceMotion();running=true;tick(0);};
 auto sustained=[&](int samples,uint32_t period,const char*reason){for(int i=1;i<samples;++i){tick(i*period);assert(running);}tick(samples*period);assert(stopped==reason);};
 fresh();scs::readCount=4;tick(20);assert(running);scs::readCount=5;tick(40);assert(running);
 fresh();scs::samples[1]=4096;sustained(5,20,"feedback_hardware_limit");
 fresh();scs::readCount=4;sustained(25,20,"position_feedback_lost");
 // A dead bus also fails the next pose write, which may stop it before the read window runs out.
 fresh();scs::busError=1;for(int i=1;i<=25&&running;++i)tick(i*20);assert(stopped=="position_feedback_lost"||stopped=="sync_write_failed");
 fresh();scs::healthOk=false;sustained(6,100,"health_feedback_lost");
 for(int voltage:{39,66}){fresh();scs::healthVoltage=voltage;sustained(6,100,"temperature_or_voltage");}
 reset(simple,100,400);tick(0);scs::healthTemp=65;tick(100);assert(stopped=="temperature_or_voltage");
 reset(simple,100,400);owner="usb";tick(0);now=2001;serviceMotion();assert(stopped=="controller_disconnected");
 // A brief phone Wi-Fi request stall does not stop an on-board score. The
 // lease still expires after five seconds, without resuming a stopped song.
 reset({{0,10000,60,1,96,100}},100,10000);owner="wifi";tick(0);
 now=2001;serviceMotion();assert(running&&playedEventCount==1&&scoreClock.elapsed()==2001);
 now=5000;serviceMotion();assert(running&&scoreClock.elapsed()==5000);
 now=5001;serviceMotion();assert(stopped=="controller_disconnected");
 const auto disconnectedWrites=writes.size();keepAt=now;now+=50;serviceMotion();assert(!running&&writes.size()==disconnectedWrites);
 reset({{0,10000,60,1,96,100}},100,10000);owner="wifi";training=true;tick(0);now=5000;serviceMotion();assert(running);now=5001;serviceMotion();assert(stopped=="controller_disconnected");
 reset({{0,10000,60,1,96,100}},100,10000);owner="wifi";tick(0);now=1800;keepAt=now;now=6000;serviceMotion();assert(running);now=6801;serviceMotion();assert(stopped=="controller_disconnected");
 reset(simple,100,400);tick(0);glove::isArmed=false;tick(20);assert(stopped=="external_stop");
 reset(simple,100,400);tick(0);stop("stopped");auto written=writes.size();tick(1000);assert(stopped=="stopped"&&writes.size()==written);
 reset(simple,100,400);scs::busError=1;tick(0);assert(stopped=="sync_write_failed");
 reset(simple,100,400);outputOk=false;tick(0);assert(stopped=="hold_limit_write_readback_failed");
 // Fixed-rate training follows deadlines despite stalled feedback.
 reset(simple,100,400);running=false;assert(startPattern(2,1,100,100,100,"usb"));tick(20);assert(running&&!initializing&&patternSequence.step==0);tick(350);assert(patternSequence.step==1&&mask==0);tick(530);assert(patternSequence.step==2&&mask==10);tick(880);assert(patternSequence.step==3&&mask==0);tick(1060);assert(stopped=="completed");
 // Only fastest mode follows feedback. It has no fixed dwell or1800ms stop.
 reset(simple,100,400);running=false;assert(startPattern(2,1,0,100,100,"usb"));tick(20);assert(running&&initializing);tick(1801);assert(running&&initializing);
 nativeStopped(27);tick(1821);assert(running&&!initializing&&mask==21&&patternSequence.step==0);tick(1821);assert(patternSequence.step==0);
 for(int s=0;s<5;++s){scs::sampleMoving[s]=0;scs::sampleSpeed[s]=2400;}tick(5000);assert(running&&patternSequence.step==0);
 for(int s=0;s<5;++s){scs::sampleMoving[s]=1;scs::sampleSpeed[s]=0;}tick(5020);assert(running&&patternSequence.step==0);
 nativeStopped(50);tick(5040);assert(patternSequence.step==1&&mask==0);tick(5040);assert(patternSequence.step==1);
 nativeStopped(27);tick(5060);assert(patternSequence.step==2&&mask==10);
 nativeStopped(50);tick(5080);assert(patternSequence.step==3&&mask==0);
 nativeStopped(27);tick(5100);assert(stopped=="completed");
 reset(simple,100,400);running=false;assert(startPattern(2,1,0,100,100,"usb"));tick(20);stop("stopped");const auto stoppedPatternWrites=writes.size();nativeStopped(50);tick(40);assert(!running&&writes.size()==stoppedPatternWrites&&stopped=="stopped");
 int cases=0;
 // Synthetic five-bit sweeps exercise each key independently under every timing mode.
 std::vector<pgl::Event>sweep;
 for(uint8_t finger=1;finger<=5;++finger)sweep.push_back({uint32_t((finger-1)*200),120,60,finger,96,100});
 for(auto family:{scs::Family::STS,scs::Family::SCS})for(int rate:{50,100,200,1000})for(int feedbackMode:{0,1}){
  scs::pf.family=family;scs::pf.range=family==scs::Family::STS?4095:1023;reset(sweep,rate,1000);
  const uint32_t deadline=100000/rate;
  for(uint32_t t=0;running&&t<=deadline;t+=5){
   if(feedbackMode)nativeStopped(10);
   tick(t);
  }
  assert(stopped=="completed"&&playedEventCount==5&&now==deadline);
  for(int slot=0;slot<5;++slot){
   assert(hasWrite(slot*20000/rate,slot,500));
   uint32_t release=(slot*200+120)*100/rate;
   assert(hasWrite((release+4)/5*5,slot,900));
  }
  ++cases;
 }
 for(int arg=1;arg<argc;++arg){std::ifstream file(argv[arg],std::ios::binary);assert(file);std::vector<uint8_t>blob((std::istreambuf_iterator<char>(file)),{});pgl::Validator validator;assert(validator.header(blob.data(),blob.size()));
  std::vector<pgl::Event>events;for(uint32_t i=0;i<validator.count;++i){const uint8_t*b=blob.data()+128+16*i;assert(validator.add(b));events.push_back(pgl::event(b));}assert(validator.finish());
  for(auto family:{scs::Family::STS,scs::Family::SCS})for(int rate:{50,100,200,1000})for(int feedbackMode:{0,1}){
   scs::pf.family=family;scs::pf.range=family==scs::Family::STS?4095:1023;reset(events,rate,pgl::u32(blob.data()+12));uint32_t deadline=(duration*100+rate-1)/rate;
   for(uint32_t t=0;running&&t<=deadline+5;t+=5){if(feedbackMode)for(int s=0;s<5;++s){int delta=int(poseTargets[s])-scs::samples[s];scs::samples[s]+=delta<0?-min(-delta,1):min(delta,1);}tick(t);}
   assert(!running&&stopped=="completed"&&playedEventCount==events.size()&&index==count&&Serial.lines.size()==1);assert(now>=deadline&&now<deadline+5);assert(!scoreClock.paused());++cases;
  }
 }
 printf("PASS actual start/sendPose/service/scheduler: %d original/synthetic PGL cases, stalled/lagging positions, 50/100/200/1000 percent, exact deadline within 5ms tick; advisory calibration, no arrival waits, capped pre-release, late catchup, live tempo, first five-finger max-speed broadcast, bounded targets, genuine hardware/health/bus/lease/stop retained\n",cases);
}
''',encoding='utf-8')
environment=os.environ.copy();vcvars=Path(os.environ.get('VCVARS64', 'C:/Program Files/Microsoft Visual Studio/2022/BuildTools/VC/Auxiliary/Build/vcvars64.bat'))
for line in subprocess.check_output(['cmd','/d','/c',f'call {vcvars} >nul && set'],encoding='utf-8',errors='replace').splitlines():
    if '=' in line and not line.startswith('='):
        key,value=line.split('=',1);environment[key.upper()]=value
compiler=shutil.which('cl.exe',path=environment['PATH']);assert compiler
subprocess.run([compiler,'/nologo','/EHsc','/std:c++17','/utf-8',str(cpp),'/Fe:'+str(exe)],cwd=root,env=environment,check=True)
fixtures=root.parents[2]/'evidence/software-20261011/reviewed-pdf-excerpts'
paths=[fixtures/(name+'.pgl') for name in ('1007271','969886','1003497','1002169','feature-hold-rest-chord-repeat')]
if '--synthetic-only' in sys.argv[1:]: paths=[]
paths.extend(Path(value) for value in sys.argv[1:] if value!='--synthetic-only')
assert all(path.exists() for path in paths),paths
subprocess.run([str(exe),*map(str,paths)],check=True)
