#pragma once
#include <stdint.h>
namespace glove {
// Protocol slots 0..4, bus IDs 1..5, score bits 0..4 all run thumb to pinky.
constexpr uint8_t FIRST_ID = 1;
constexpr int SLOT_COUNT = 5;
constexpr uint8_t ALL_MASK = (1u << SLOT_COUNT) - 1u;
constexpr uint32_t BUS_MASK = uint32_t(ALL_MASK) << FIRST_ID;
constexpr uint8_t STAGE_TOP = 20;
constexpr uint32_t STAGED_MASK = uint32_t(ALL_MASK) << (STAGE_TOP + 1 - SLOT_COUNT);
}
