/*
 * eeprom.c
 *
 *  Created on: 2017.03.31.
 *      Author: Szbuli
 */

#include "eeprom.h"
#include "i2c.h"

#define ATTEMPTS 3

void pingEEPROM() {
	uint8_t buffer = 0;
	HAL_I2C_Master_Transmit(&EEPROM_I2C, ((uint16_t) EEPROM_I2C_ADDRESS << 1), &buffer, 1, (uint32_t) 100);
}

HAL_StatusTypeDef readByteEEPROM(uint16_t address, uint8_t *data) {
	assert_param(address < 8192);

	uint8_t buffer[2] = { (address >> 8) & 0xFF, address & 0xFF };
	HAL_StatusTypeDef status = HAL_ERROR;
	for (uint8_t i = 0; i < ATTEMPTS && status != HAL_OK; i++) {
		status = HAL_I2C_Master_Transmit(&EEPROM_I2C, ((uint16_t) EEPROM_I2C_ADDRESS << 1), buffer, 2, (uint32_t) 100);
		osDelay(10);
		if (status == HAL_OK) {
			status = HAL_I2C_Master_Receive(&EEPROM_I2C, ((uint16_t) EEPROM_I2C_ADDRESS << 1), data, 1, 100);
		}
	}
	return status;
}

HAL_StatusTypeDef writeByteEEPROM(uint16_t address, uint8_t data) {
	assert_param(address < 8192);

	uint8_t buffer[3] = { (address >> 8) & 0xFF, address & 0xFF, data };
	HAL_StatusTypeDef status = HAL_ERROR;
	for (uint8_t i = 0; i < ATTEMPTS && status != HAL_OK; i++) {
		status = HAL_I2C_Master_Transmit(&EEPROM_I2C, ((uint16_t) EEPROM_I2C_ADDRESS << 1), buffer, 3, (uint32_t) 100);
		// the EEPROM does not answer while it stores the byte
		osDelay(10);
	}
	return status;
}

void writeProtectedByteEEPROM(uint16_t address, uint8_t data) {
	assert_param(address < 8192);

	if (address == 0) {
		return;
	}

	writeByteEEPROM(address, data);
}
