/*
 * Runs the real home_config.c and eeprom.c for test_settings.py. The EEPROM is simulated by the
 * test, through a few made-up registers.
 */

#include "eeprom.h"
#include "home_config.h"
#include "i2c.h"

#define PORT(offset) (*(volatile uint32_t*) (0x50000000U + (offset)))
#define PORT_EEPROM_FAILS PORT(0x00)
#define PORT_EEPROM_ADDRESS PORT(0x04)
#define PORT_EEPROM_DATA PORT(0x08)
#define PORT_RESTART PORT(0x0C)
#define PORT_STATUS PORT(0x10)
#define PORT_DEVICE_ID PORT(0x14)
#define PORT_SETTINGS PORT(0x18)
#define PORT_COMMAND PORT(0x1C)
#define PORT_VALUE PORT(0x20)
#define PORT_DONE PORT(0x24)

extern uint32_t _estack, _sbss, _ebss;
void Reset_Handler(void);

__attribute__((section(".isr_vector"), used))
static const uintptr_t vectors[] = { (uintptr_t) &_estack, (uintptr_t) Reset_Handler };

I2C_HandleTypeDef hi2c1;

HAL_StatusTypeDef HAL_I2C_Master_Transmit(I2C_HandleTypeDef *handle, uint16_t device, uint8_t *data, uint16_t size,
		uint32_t timeout) {
	if (PORT_EEPROM_FAILS) {
		return HAL_ERROR;
	}
	PORT_EEPROM_ADDRESS = data[0] << 8 | data[1];
	if (size == 3) {
		PORT_EEPROM_DATA = data[2];
	}
	return HAL_OK;
}

HAL_StatusTypeDef HAL_I2C_Master_Receive(I2C_HandleTypeDef *handle, uint16_t device, uint8_t *data, uint16_t size,
		uint32_t timeout) {
	if (PORT_EEPROM_FAILS) {
		return HAL_ERROR;
	}
	*data = PORT_EEPROM_DATA;
	return HAL_OK;
}

osStatus osDelay(uint32_t milliseconds) {
	return osOK;
}

GPIO_PinState HAL_GPIO_ReadPin(GPIO_TypeDef *port, uint16_t pin) {
	return GPIO_PIN_SET;
}

void HAL_GPIO_WritePin(GPIO_TypeDef *port, uint16_t pin, GPIO_PinState state) {
}

void assert_failed(uint8_t *file, uint32_t line) {
	// stops with neither PORT_RESTART nor PORT_DONE set, so the tests fail
	for (;;) {
	}
}

void HAL_NVIC_SystemReset(void) {
	PORT_RESTART = 1;
	for (;;) {
	}
}

void Reset_Handler(void) {
	for (uint32_t *target = &_sbss; target < &_ebss;) {
		*target++ = 0;
	}
	PORT_STATUS = readConfigOnStartup();
	PORT_DEVICE_ID = homeConfig.deviceId;
	PORT_SETTINGS = homeConfig.tamper << 8 | homeConfig.heartbeat;
	uint32_t command = PORT_COMMAND;
	if (command == 1) {
		configureTamper(PORT_VALUE);
	} else if (command == 2) {
		configureHeartbeat(PORT_VALUE);
	}
	PORT_DONE = 1;
	for (;;) {
	}
}
