/*
 * home_config.c
 *
 *  Created on: 2017.05.23.
 *      Author: Szbuli
 */

#include "home_config.h"
#include "can_support.h"
#include "eeprom.h"
#include "can-ids.h"
#include "gpio.h"

HomeConfig homeConfig;

void blinkRapid() {
	HAL_GPIO_WritePin(BUSY_LED_GPIO_Port, BUSY_LED_Pin, GPIO_PIN_RESET);
	osDelay(50);
	HAL_GPIO_WritePin(BUSY_LED_GPIO_Port, BUSY_LED_Pin, GPIO_PIN_SET);
	osDelay(50);
	HAL_GPIO_WritePin(BUSY_LED_GPIO_Port, BUSY_LED_Pin, GPIO_PIN_RESET);
	osDelay(50);
	HAL_GPIO_WritePin(BUSY_LED_GPIO_Port, BUSY_LED_Pin, GPIO_PIN_SET);
	osDelay(50);
	HAL_GPIO_WritePin(BUSY_LED_GPIO_Port, BUSY_LED_Pin, GPIO_PIN_RESET);
}

void checkAndDoFactoryResetIfNeeded() {
	GPIO_PinState factoryResetState = HAL_GPIO_ReadPin(FACTORY_RESET_GPIO_Port, FACTORY_RESET_Pin);
	if (factoryResetState == GPIO_PIN_SET) {
		return;
	}

	osDelay(5000);
	factoryResetState = HAL_GPIO_ReadPin(FACTORY_RESET_GPIO_Port, FACTORY_RESET_Pin);
	if (factoryResetState == GPIO_PIN_SET) {
		HAL_GPIO_WritePin(BUSY_LED_GPIO_Port, BUSY_LED_Pin, GPIO_PIN_RESET);
		return;
	}
	blinkRapid();
	HAL_GPIO_WritePin(BUSY_LED_GPIO_Port, BUSY_LED_Pin, GPIO_PIN_SET);
	factoryReset();
	blinkRapid();
	HAL_NVIC_SystemReset();
}

HAL_StatusTypeDef readConfigOnStartup() {
	uint8_t deviceIdPart0;
	uint8_t deviceIdPart1;

	if (readByteEEPROM(ADDRESS_DEVICE_ID_PART_0, &deviceIdPart0) != HAL_OK
			|| readByteEEPROM(ADDRESS_DEVICE_ID_PART_1, &deviceIdPart1) != HAL_OK
			|| readByteEEPROM(ADDRESS_TAMPER, &homeConfig.tamper) != HAL_OK
			|| readByteEEPROM(ADDRESS_HEARTBEAT, &homeConfig.heartbeat) != HAL_OK) {
		return HAL_ERROR;
	}
	homeConfig.deviceId = deviceIdPart0 | deviceIdPart1 << 8;
	return HAL_OK;
}

void factoryReset() {
	writeByteEEPROM(ADDRESS_DEVICE_ID_PART_0, 0xFF);
	writeByteEEPROM(ADDRESS_DEVICE_ID_PART_1, 0xFF);
	writeByteEEPROM(ADDRESS_TAMPER, 0);
	writeByteEEPROM(ADDRESS_HEARTBEAT, 1);
}

static void saveSetting(uint16_t address, uint8_t value) {
	uint8_t savedValue;
	if (readByteEEPROM(address, &savedValue) == HAL_OK && savedValue == value) {
		// a restart would switch off the relays
		return;
	}
	writeByteEEPROM(address, value);

	osDelay(100);
	HAL_NVIC_SystemReset();
}

void configureTamper(uint8_t state) {
	saveSetting(ADDRESS_TAMPER, state);
}

void configureHeartbeat(uint8_t state) {
	saveSetting(ADDRESS_HEARTBEAT, state);
}
