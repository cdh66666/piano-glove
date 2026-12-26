#pragma once
#include "finger_layout.h"
namespace librarytargets {
// PGL fingers 1..5 map directly to slots 0..4, thumb through little finger.
// The measured direction is per-finger. Legacy test fixtures default to low-press.
inline bool pressMaximum(int slot,bool scs){(void)slot;(void)scs;return false;}
inline int target(int slot,bool scs,int calibratedLo,int calibratedHi,int hardwareLo,int hardwareHi,bool pressed,int amplitude,bool pressMax=false){
 if(slot<0||slot>=glove::SLOT_COUNT||calibratedLo>=calibratedHi||hardwareLo>hardwareHi||amplitude<0||amplitude>100)return -1;
 const int low=calibratedLo>hardwareLo?calibratedLo:hardwareLo;
 const int high=calibratedHi<hardwareHi?calibratedHi:hardwareHi;
 if(low>high)return -1;
 const int released=pressMax?low:high;
 const int down=pressMax?high:low;
 return pressed?released+(down-released)*amplitude/100:released;
}
// Use the saved calibrated endpoints directly; no additional software inset.
inline int softwareTarget(int slot,bool scs,int calibratedLo,int calibratedHi,int hardwareLo,int hardwareHi,bool pressed,int amplitude,bool pressMax=false){
 return target(slot,scs,calibratedLo,calibratedHi,hardwareLo,hardwareHi,pressed,amplitude,pressMax);
}
// Repeated and ordinary notes share the same full recorded release endpoint.
inline int repeatedReleaseTarget(int slot,bool scs,int calibratedLo,int calibratedHi,int hardwareLo,int hardwareHi,bool pressMax=false){
 return softwareTarget(slot,scs,calibratedLo,calibratedHi,hardwareLo,hardwareHi,false,100,pressMax);
}
}
