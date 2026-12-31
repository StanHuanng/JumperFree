cmake_minimum_required(VERSION 3.22)
set(BASE ${CMAKE_CURRENT_LIST_DIR}/../mini-f103/firmware)
set(CMAKE_TOOLCHAIN_FILE ${BASE}/cmake/arm-none-eabi.cmake CACHE FILEPATH "")
project(MiniRevC C ASM)
option(RC_LOAD_TRIAL "Build the separate supervised bench-load target" OFF)
set(NAME mini_revc)
if(RC_LOAD_TRIAL)
    set(NAME mini_revc_load_trial)
endif()
add_executable(${NAME}
    ${BASE}/startup/startup_stm32f103xb.s
    ${BASE}/app/Src/system_stm32f1xx.c ${BASE}/app/Src/syscalls.c
    ../../src/jf2_state.c ../../src/jf2_protocol.c ../../src/jf2_crc.c
    supervisor.c routing.c controller.c sense.c diag.c boot_light.c inhibit_f103.c main.c peripherals.c)
target_compile_definitions(${NAME} PRIVATE STM32F103xB JF2_MINI_REVC)
if(RC_LOAD_TRIAL)
    target_compile_definitions(${NAME} PRIVATE RC_LOAD_TRIAL)
endif()
target_include_directories(${NAME} PRIVATE ../../include ${BASE}/cmsis/core ${BASE}/cmsis/device)
set(CPU -mcpu=cortex-m3 -mthumb)
# Keep __FILE__ in assertion messages independent of the local checkout.
get_filename_component(FW_ROOT "${CMAKE_CURRENT_SOURCE_DIR}/../.." ABSOLUTE)
set(JF_SOURCE_PREFIX "firmware" CACHE STRING "Path prefix for firmware assertion messages")
target_compile_options(${NAME} PRIVATE ${CPU} -Os -g3 -ffunction-sections -fdata-sections
    "$<$<COMPILE_LANGUAGE:C>:-fmacro-prefix-map=${FW_ROOT}=${JF_SOURCE_PREFIX}>"
    $<$<COMPILE_LANGUAGE:C>:-std=gnu11;-Wall;-Wextra;-Werror;-fstack-usage;-UNDEBUG>)
set(LD ${CMAKE_CURRENT_LIST_DIR}/revc.ld)
target_link_options(${NAME} PRIVATE ${CPU} --specs=nosys.specs -T${LD}
    -Wl,--gc-sections,-Map=${NAME}.map,--print-memory-usage,--no-warn-rwx-segments)
set_target_properties(${NAME} PROPERTIES LINK_DEPENDS ${LD})
add_custom_command(TARGET ${NAME} POST_BUILD
    COMMAND ${CMAKE_SIZE} $<TARGET_FILE:${NAME}>
    COMMAND ${CMAKE_OBJCOPY} -O binary $<TARGET_FILE:${NAME}> ${NAME}.bin
    COMMAND ${CMAKE_OBJCOPY} -O ihex $<TARGET_FILE:${NAME}> ${NAME}.hex)
