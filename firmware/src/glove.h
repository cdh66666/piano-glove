// 手套业务模型：5 个槽位 -> 舵机、校准表、按压/松开、扫频、自检序列
#pragma once

#include <Arduino.h>
#include "scs_bus.h"
#include "finger_layout.h"

namespace glove {


enum Dir : uint8_t {
  DIR_PRESS_MAX = 0,   // 往数值大的一端按下去（默认）
  DIR_PRESS_MIN = 1,   // 往数值小的一端按下去
};

struct Slot {
  uint8_t  id      = 1;        // 该槽位对应的舵机 ID
  uint16_t lo      = 0;        // 校准采样下限
  uint16_t standby = 2048;     // 松开（手指自然伸直）位置
  uint16_t hi      = 0;        // 校准采样上限
  bool     valid   = false;    // 该槽校准是否有效
  Dir      dir     = DIR_PRESS_MAX;
  bool     online  = false;    // 最近一次读取是否成功
  int16_t  last    = -1;       // 最近一次读到的位置，-1 = 未知
};

void    begin();
void    tick();
void    markCommand();       // 命令刚处理完，让后台轮询先让出总线

const char *name(int s);
Slot       &slot(int s);
int         slotOfId(uint8_t id);

bool    calibrated();
bool    armed();
void    setArmed(bool on);
uint8_t onlineMask();
bool    allOnline();

bool    refresh(int s);
bool    refreshAll();

bool    torqueSlot(int s, bool on);
void    torqueAll(bool on);
void    safe();
struct ArmCheck{bool registersOk=false,feedbackOk=false,limitsOk=false;int registerError=0,feedbackError=0,limitError=0,torque=-1,goal=-1,position=-1,minimum=-1,maximum=-1,responseLevel=-1,responseError=0;};
  bool inspectArmSlot(int s,ArmCheck &out);
  const char *armFailure();
  bool armPrepareCurrent(uint8_t mask=ALL_MASK);
  bool    armAtCurrent(uint8_t mask = ALL_MASK);  // Fail closed unless off/goal/current readbacks agree.
  bool    armLibraryAtCurrent(uint8_t mask = ALL_MASK, bool offhandTest = false); // Scoped library slack or explicit nonpersistent bench recovery.
  bool    armLibrarySoftwarePose(uint8_t selected, int amplitude); // Musical pose; calibration drift/arrival are advisory, hardware checks remain.
  int     armLibraryLastPosition(int s);
  int     armLibraryHardwareMinimum(int s);
  int     armLibraryHardwareMaximum(int s);

uint16_t pressPos(int s, uint8_t depthPct);
uint16_t releasePos(int s);
uint16_t pressEnd(int s);     // 按到底的那一端（由 dir 决定）
uint16_t releaseEnd(int s);   // 完全松开的那一端
uint8_t  snapStandby();       // 把静止位对齐到松开端，返回被修正的槽位掩码

bool    pressSlot(int s, uint16_t speed, uint8_t acc);
bool    releaseSlot(int s, uint16_t speed, uint8_t acc);
bool    moveRaw(uint8_t id, uint16_t pos, uint16_t speed, uint8_t acc);

bool benchMove(uint8_t id,uint16_t pos,uint16_t speed);
bool benchGroup(uint8_t mask,const uint16_t positions[SLOT_COUNT],uint16_t speed);
bool benchActive();
const char *benchFailure();
void benchTick();
bool benchKeep();
uint16_t benchActualSpeed();
bool calOrigin();
const char *originFailure();
uint32_t originEpoch();

bool mountStart();
bool mountKeep();
bool mountStop();
void mountTick();
bool mountActive();
uint8_t mountReadyMask();
int mountPosition(int id);
int mountTarget();
int mountSpeed();
const char *mountReason();

bool    setMap(int s, uint8_t id);
void    setDir(int s, Dir d);
void    remapId(uint8_t oldId, uint8_t newId);

void    calClear();
void    invalidateCalibration();
void    calCapture(int s, uint16_t mn, uint16_t st, uint16_t mx);
bool    calSave();
bool    saveManualCalibration(const uint16_t released[SLOT_COUNT], const uint16_t pressed[SLOT_COUNT]);
int     calInvalidSlot();
bool    motionCalibrationSupported();
int     calValidCount();

void     autoStart();
bool     autoActive();
void     autoFinish();
void     autoCancel();
uint32_t autoSamples(int s);
int16_t  autoLast(int s);
uint16_t autoMin(int s);       // 原始极值（可能被离群读数污染）
uint16_t autoMax(int s);
uint16_t autoLo(int s);        // 稳健区间：从采样轨迹主簇里算出来的，剔掉了离群
uint16_t autoHi(int s);
uint32_t autoDrop(int s);      // 被判为离群、没进稳健区间的样本数
uint32_t autoBad(int s);       // 读到无效位置（负值）的次数，压根没进轨迹
bool     autoWrap(int s);      // 行程跨过编码器 0/4095 接缝 —— 这套装法算不了行程
int      autoHistBins();       // 轨迹直方图的桶数
uint16_t autoHistBw();         // 每个桶覆盖多少计数（随量程走）
uint16_t autoHist(int s, int b);

// 扫频：行程 depth% 、频率 freq、持续 dur
bool     sweepStart(uint8_t mask, uint16_t freqMilliHz, uint8_t depthPct, uint32_t durMs,
                    uint16_t speed, uint8_t acc);
void     sweepStop();
bool     sweepActive();
uint16_t sweepFreqMilliHz();
uint8_t  sweepDepth();
uint32_t sweepElapsedMs();

bool    demoActive();
void    demoStart();

// ---- 速度实测（RATE）----
//
// 定义：一次完整行程 = 最小 → 最大 → 最小（往返各一次）。
// 板子驱动选中的舵机跑 cycles 次完整行程，**每次都等舵机真正到位再走下一半程**，
// 所以量出来的是「这套机械 + 这个速度设定」实际能跑到的频率，不是命令频率。
//
// 输出（跑完自动打印）：
//   RATE_DONE cycles=3 half_ms=78.3 full_ms=156.6 hz=6.39 slow_ms=84.1 lost=0
//
// hz = 1000 / full_ms。演奏要 6 Hz 就得 hz >= 6。
bool     rateStart(uint8_t mask, uint16_t speed, uint8_t acc, uint8_t depthPct, uint16_t cycles);
bool     rateHome(uint8_t id);
uint8_t  rateHomeId(); // Nonzero also after completion, so pollers can identify the result.
int      rateHomeAt();
int      rateHomeAfter();
void     rateStop();
bool     rateActive();
uint16_t rateDone();          // 已完成几次完整行程
uint16_t rateCycles();
uint32_t rateHalfUs();        // 已完成半程的平均耗时（微秒）
uint32_t rateSlowUs();        // 最慢的一个半程（超时说明跟不上）
uint16_t rateLost();          // 有多少个半程是超时放弃的

// 前置检查：返回第一个"行程过小"的槽位号（校准不到位/范围太窄），没有则 -1。
int      rateBadSlot(uint8_t mask, uint8_t depthPct);

uint16_t pressSpeed();
uint8_t  pressAcc();
void     setPressProfile(uint16_t speed, uint8_t acc);

void    load();
void    save();

// 型号 / 位置量程的持久化。
// 开机探测成功时是探测值说了算；探测**失败**时靠这里存的兜底 ——
// 否则用户手动 `PROFILE SC09` 之后一断电重启又被打回 4095，
// 症状是"明明设好了，重启就坏"。手动设置也是一种事实，该记住。
void    loadProfile();
void    saveProfile();

}  // namespace glove
