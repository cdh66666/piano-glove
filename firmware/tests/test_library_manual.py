"""Compile the real calibration HTTP handlers and verified five-slot save with no hardware."""
from pathlib import Path
import json
import os
import shutil
import subprocess

root = Path(__file__).resolve().parent
source = (root.parent/'src/device_library.cpp').read_text(encoding='utf-8')
glove = (root.parent/'src/glove.cpp').read_text(encoding='utf-8')
device = source[source.index('static bool calibrationBusy()'):source.index('static void serveAudio()')]
storage = glove[glove.index('struct SavedCalibration'):glove.index('static char g_originFailure')]
load = glove[glove.index('void load() {'):glove.index('void loadProfile() {')]
parse = source[source.index('static bool httpInteger('):source.index('static bool scoreReadAllowed(')]
valid = source[source.index('static bool calibrationValid('):source.index('static bool patternPreparationReady(')]
test = r'''
#include "../src/finger_layout.h"
#include "../src/library_controller.h"
#include "../src/cal_circle.h"
#include "../src/library_targets.h"
#include <assert.h>
#include <stdlib.h>
#include <stdio.h>
#include <string>
#include <map>
#include <iostream>
#include <vector>
struct String : std::string {
 using std::string::string;
 String(const std::string &n):std::string(n){}
 String(int n):std::string(std::to_string(n)){}
};
struct Web {
 std::map<std::string,String> fields;
 std::string token="phone-1";int code;String body;
 String arg(const char*k){return fields.count(k)?fields.at(k):String("");}
 String header(const char*){return token;}
 int args(){return int(fields.size());}
 void sendHeader(const char*,const char*){}
 void send(int c,const char*,String msg){code=c;body=msg;}
}web;
String failure;
bool running=false,initializing=false,exclusiveBusy=false,incoming=false;
int uploadSlot=0,limitsSaved=0;
namespace scs{
enum class Family{STS,SCS};
constexpr int BROADCAST_ID=254;
struct Profile{int range=4095;bool probed=true;Family family=Family::STS;}pf;
const Profile& profile(){return pf;}
}
namespace glove{
enum Dir:uint8_t{DIR_PRESS_MAX,DIR_PRESS_MIN};
struct Slot{int id=0;uint16_t lo=0,standby=0,hi=0;Dir dir=DIR_PRESS_MIN;bool valid=false,online=false;int last=-1;}g_slot[SLOT_COUNT];
Slot&slot(int s){return g_slot[s];}
struct ArmCheck{bool feedbackOk=false,registersOk=false,limitsOk=false;int position=-1,minimum=-1,maximum=-1,torque=-1;};
bool g_armed=false,g_calibrated=false,busy=false;
int liveTorque=0,missing=-1,lower=0,upper=4095,reads=0;
bool inspectArmSlot(int i,ArmCheck&r){
 ++reads;if(i==missing)return false;
 r.feedbackOk=r.registersOk=r.limitsOk=true;r.position=100+i;r.minimum=lower;r.maximum=upper;r.torque=liveTorque;
 return true;
}
bool armed(){return g_armed;}bool calibrated(){return g_calibrated;}
bool autoActive(){return busy;}bool demoActive(){return false;}bool mountActive(){return false;}
bool benchActive(){return false;}bool rateActive(){return false;}bool sweepActive(){return false;}
int releaseEnd(int s){return slot(s).dir==DIR_PRESS_MAX?slot(s).lo:slot(s).hi;}
int pressEnd(int s){return slot(s).dir==DIR_PRESS_MAX?slot(s).hi:slot(s).lo;}
struct Memory{
 std::vector<uint8_t> record;bool fail=false;int commits=0;
 size_t putBytes(const char*,const void*p,size_t n){if(fail)return 0;const uint8_t*b=(const uint8_t*)p;record.assign(b,b+n);++commits;return n;}
 size_t getBytes(const char*,void*p,size_t n){assert(n==record.size());memcpy(p,record.data(),n);return n;}
 size_t getBytesLength(const char*){return record.size();}
 bool isKey(const char*){return !record.empty();}
 void begin(const char*,bool){}
 int getUInt(const char*,int x){return x;}int getUShort(const char*,int x){return x;}
 int getUChar(const char*,int x){return x;}bool getBool(const char*,bool x){return x;}
}prefs;
int g_originEpoch=0,g_speed=0,g_acc=0;void keyOf(char*,size_t,int,const char*){}int midPos(){return 512;}
''' + storage + load + r'''
}
''' + parse + valid + device + r'''
int main(){
 using namespace glove;
 for(int i=0;i<5;i++){slot(i).id=i+1;web.fields["release"+std::to_string(i+1)]=String(i%2?4000:21);
 web.fields["press"+std::to_string(i+1)]=String(i%2?150:3900);}
 web.fields["release1"]="0";web.fields["press1"]="4095";web.fields["press5"]="22";
 serveCalibration();assert(web.code==200);std::cout<<web.body<<"\n";assert(prefs.commits==0);
 auto reject=[](){saveCalibration();assert(web.code==400);};
 running=true;int before=reads;reject();assert(before==reads);running=false;
 g_armed=true;reject();assert(before==reads);g_armed=false;
 busy=true;reject();busy=false;incoming=true;reject();incoming=false;
 liveTorque=1;reject();liveTorque=0;missing=4;reject();missing=-1;
 scs::pf.probed=false;reject();scs::pf.probed=true;
 lower=1;reject();lower=0;slot(1).id=8;reject();slot(1).id=2;
 web.token="";reject();web.token="phone-1";
 web.fields["other"]="1";reject();web.fields.erase("other");
 for(const char*bad:{"", "-3","21","23.4","4096","0x18"}){web.fields["press5"]=bad;reject();}
 web.fields["press5"]="22";assert(prefs.commits==0&&!calibrated());
 saveCalibration();assert(web.code==200&&prefs.commits==1&&calibrated()&&!armed());
 for(auto &sl:g_slot)sl=Slot();g_calibrated=false;glove::load();assert(calibrated()&&!armed());
 for(int s=0;s<5;s++){
  assert(slot(s).id==s+1&&slot(s).valid);
  assert(releaseEnd(s)==std::stoi(web.fields["release"+std::to_string(s+1)]));
  assert(pressEnd(s)==std::stoi(web.fields["press"+std::to_string(s+1)]));
  assert(slot(s).standby==releaseEnd(s));
 }
 serveCalibration();std::cout<<web.body<<"\n";
 prefs.fail=true;web.fields["press1"]="133";reject();
 assert(prefs.commits==1&&!calibrated()&&!armed()&&pressEnd(0)==4095);
}
'''
cpp=root/'library_manual_generated.cpp';exe=root/'library_manual_generated.exe'
cpp.write_text(test,encoding='utf-8')
environment=os.environ.copy()
vcvars=Path(os.environ.get('VCVARS64','D:/AI_Workspace/ai-models/vs-build-tools/VC/Auxiliary/Build/vcvars64.bat'))
for line in subprocess.check_output(['cmd','/d','/c',f'call {vcvars} >nul && set'],encoding='utf-8',errors='replace').splitlines():
    if '=' in line and not line.startswith('='):
        key,value=line.split('=',1);environment[key.upper()]=value
compiler=shutil.which('cl.exe',path=environment['PATH']);assert compiler
subprocess.run([compiler,'/nologo','/EHsc','/std:c++17','/utf-8',str(cpp),'/Fe:'+str(exe)],cwd=root,env=environment,check=True)
a,b=[json.loads(x) for x in subprocess.check_output([str(exe)],text=True).splitlines()]
assert a['can_save'] and all(x['release'] is None and x['press'] is None for x in a['feedback'])
assert b['calibrated'] and b['can_save'] and b['axes']==5 and b['first_id']==1
assert [x['position'] for x in b['feedback']]==[100,101,102,103,104]
assert [x['dir'] for x in b['feedback']]==['max','min','max','min','max']
print('PASS manual five-finger HTTP read/save: disarmed idle only, motion-free, live limits, equal/invalid rejection, full span, one-count span, mixed directions and NVS reload')
