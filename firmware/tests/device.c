/*
 * A minimal firmware for test_ota.py. It contains the real ota.c and ota_flash.c, but
 * talks to the emulator through a few made-up registers instead of the CAN peripheral.
 */

#include "stm32f1xx.h"
#include "ota/ota.h"

#define PORT(offset) (*(volatile uint32_t*) (0x50000000U + (offset)))
#define PORT_STARTED PORT(0x00)
#define PORT_RX_READY PORT(0x04)
#define PORT_RX_TOPIC PORT(0x08)
#define PORT_RX_LENGTH PORT(0x0C)
#define PORT_UPTIME PORT(0x10)
#define PORT_RESTART PORT(0x14)
#define PORT_TX_BYTE PORT(0x18)
#define PORT_TX_SEND PORT(0x1C)
#define PORT_HANG PORT(0x20)
#define PORT_RX_DATA ((volatile uint8_t*) 0x50000040U)

#define BEHAVIOR_GOOD 0
#define BEHAVIOR_HANGS 1
#define BEHAVIOR_MUTE 2

extern uint32_t _estack, _sidata, _sdata, _edata, _sbss, _ebss;
void Reset_Handler(void);

__attribute__((section(".isr_vector"), used))
static const uintptr_t vectors[] = { (uintptr_t) &_estack, (uintptr_t) Reset_Handler };

/* Makes the image about as large as the real one */
__attribute__((used)) static const uint8_t filler[25000] = { [0 ... 24999] = BUILD_NUMBER };

void otaSendReply(const uint8_t *data, uint8_t length) {
	for (uint8_t i = 0; i < length; i++) {
		PORT_TX_BYTE = data[i];
	}
	PORT_TX_SEND = 1;
}

void otaRestart(void) {
	PORT_RESTART = 1;
	for (;;) {
	}
}

void Reset_Handler(void) {
	uint32_t *source = &_sidata;
	for (uint32_t *target = &_sdata; target < &_edata;) {
		*target++ = *source++;
	}
	for (uint32_t *target = &_sbss; target < &_ebss;) {
		*target++ = 0;
	}
	PORT_STARTED = filler[(PORT_UPTIME & 0xFF)];

	for (;;) {
		if (BEHAVIOR == BEHAVIOR_HANGS) {
			PORT_HANG = 1;
			for (;;) {
			}
		}
		IWDG->KR = 0xAAAA;
		if (otaTrialExpired(PORT_UPTIME)) {
			otaRestart();
		}
		if (PORT_RX_READY && BEHAVIOR != BEHAVIOR_MUTE) {
			uint8_t data[8];
			for (uint8_t i = 0; i < 8; i++) {
				data[i] = PORT_RX_DATA[i];
			}
			otaHandleMessage(PORT_RX_TOPIC, data, PORT_RX_LENGTH);
		}
	}
}
