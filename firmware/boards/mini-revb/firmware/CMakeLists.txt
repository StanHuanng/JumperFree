cmake_minimum_required(VERSION 3.22)

# Rev B only. Share CMSIS, toolchain, startup and unchanged drivers with Mini.
set(MINI_COMMON ${CMAKE_CURRENT_LIST_DIR}/../../mini-f103/firmware)
set(CMAKE_TOOLCHAIN_FILE ${MINI_COMMON}/cmake/arm-none-eabi.cmake CACHE FILEPATH "")
if(NOT CMAKE_BUILD_TYPE)
  set(CMAKE_BUILD_TYPE MinSizeRel)
endif()

project(JF_MINI C ASM)

# Shared JF2 core (firmware/src + firmware/include), board profile mini
set(JF2_CORE ${CMAKE_CURRENT_LIST_DIR}/../../..)
set(CMAKE_EXPORT_COMPILE_COMMANDS TRUE)

add_executable(JF_MINI
  ${MINI_COMMON}/startup/startup_stm32f103xb.s
  ${MINI_COMMON}/app/Src/system_stm32f1xx.c
  ${MINI_COMMON}/app/Src/syscalls.c
  app/Src/board.c
  app/Src/adc.c
  app/Src/ws2812.c
  ${MINI_COMMON}/app/Src/ch446q.c
  app/Src/matrix.c
  app/Src/scope.c
  app/Src/live.c
  app/Src/logic_dma.c
  app/Src/fast_link.c
  app/Src/jf2_link.c
  app/Src/main.c
  app/Src/revb_i2c.c
  ${JF2_CORE}/src/jf2_protocol.c
  ${JF2_CORE}/src/jf2_state.c
  ${JF2_CORE}/src/jf2_crc.c
)

target_include_directories(JF_MINI PRIVATE
  app/Inc
  ${MINI_COMMON}/app/Inc
  ${JF2_CORE}/include
  ${MINI_COMMON}/cmsis/core
  ${MINI_COMMON}/cmsis/device
)

target_compile_definitions(JF_MINI PRIVATE STM32F103xB JF2_PROFILE_MINI JF2_MINI_REVB)

set(CPU_FLAGS -mcpu=cortex-m3 -mthumb)
target_compile_options(JF_MINI PRIVATE
  ${CPU_FLAGS} -g3 -ffunction-sections -fdata-sections -Wall -Wextra
  $<$<COMPILE_LANGUAGE:C>:-std=gnu11>
  $<$<COMPILE_LANGUAGE:ASM>:-x assembler-with-cpp>
)

target_link_options(JF_MINI PRIVATE
  # Full newlib: the JF2 core prints uint64 with PRIu64 (no %llu in nano)
  ${CPU_FLAGS} --specs=nosys.specs
  -T${CMAKE_CURRENT_LIST_DIR}/STM32F103CB_FLASH.ld
  -Wl,--gc-sections -Wl,-Map=${CMAKE_CURRENT_BINARY_DIR}/JF_MINI.map
  -Wl,--print-memory-usage -Wl,--no-warn-rwx-segments
)
set_target_properties(JF_MINI PROPERTIES
  LINK_DEPENDS ${CMAKE_CURRENT_LIST_DIR}/STM32F103CB_FLASH.ld)

add_custom_command(TARGET JF_MINI POST_BUILD
  COMMAND ${CMAKE_SIZE} $<TARGET_FILE:JF_MINI>
  COMMAND ${CMAKE_OBJCOPY} -O binary $<TARGET_FILE:JF_MINI> JF_MINI.bin
)

set_source_files_properties(app/Src/live.c app/Src/logic_dma.c app/Src/fast_link.c ${JF2_CORE}/src/jf2_crc.c PROPERTIES COMPILE_OPTIONS "-O3;-fstack-usage")
