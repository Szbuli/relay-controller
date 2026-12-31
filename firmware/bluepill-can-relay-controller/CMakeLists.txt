cmake_minimum_required(VERSION 3.22)

#
# This file is generated only once,
# and is not re-generated if converter is called multiple times.
#
# User is free to modify the file as much as necessary
#

# Setup compiler settings
set(CMAKE_C_STANDARD 11)
set(CMAKE_C_STANDARD_REQUIRED ON)
set(CMAKE_C_EXTENSIONS ON)


# Define the build type
if(NOT CMAKE_BUILD_TYPE)
    set(CMAKE_BUILD_TYPE "Debug")
endif()

# Set the project name
set(CMAKE_PROJECT_NAME bluepill-can-relay-controller)

# Include toolchain file
include("cmake/gcc-arm-none-eabi.cmake")

# Enable compile command to ease indexing with e.g. clangd
set(CMAKE_EXPORT_COMPILE_COMMANDS TRUE)

# Enable CMake support for ASM and C languages
enable_language(C ASM)

# Core project settings
project(${CMAKE_PROJECT_NAME})
message("Build type: " ${CMAKE_BUILD_TYPE})

# Create an executable object type
add_executable(${CMAKE_PROJECT_NAME})

# Add STM32CubeMX generated sources
add_subdirectory(cmake/stm32cubemx)

# Add sources to executable
target_sources(${CMAKE_PROJECT_NAME} PRIVATE
    Src/CAN/can_support.c
    Src/config/ha_auto_discovery.c
    Src/config/home_config.c
    Src/eeprom/eeprom.c
    Src/log/home_log.c
    Src/ota/ota.c
    Src/ota/ota_flash.c
    Src/relay/relay.c
    Src/tamper/tamper.c
)

target_include_directories(${CMAKE_PROJECT_NAME} PRIVATE
    Inc/CAN
    Inc/config
    Inc/eeprom
    Inc/log
    Inc/ota
    Inc/relay
    Inc/tamper
)

# CubeMX declares the sleep hooks of FreeRTOS with a pointer parameter, GCC 14 and later reject the call
set_source_files_properties(Middlewares/Third_Party/FreeRTOS/Source/portable/GCC/ARM_CM3/port.c PROPERTIES
    COMPILE_OPTIONS -Wno-int-conversion
)

set_target_properties(${CMAKE_PROJECT_NAME} PROPERTIES LINK_DEPENDS ${CMAKE_SOURCE_DIR}/slot.ld)

# Add linked libraries
target_link_libraries(${CMAKE_PROJECT_NAME}
    stm32cubemx
)
