/* Shared with the bootloader, which has no HAL */

#include "ota/ota_flash.h"
#include "stm32f1xx.h"
#include <string.h>

uint32_t otaCrc32(const uint8_t *data, uint32_t length) {
	uint32_t crc = 0xFFFFFFFFU;
	while (length--) {
		crc ^= *data++;
		for (uint8_t bit = 0; bit < 8; bit++) {
			crc = (crc >> 1) ^ (0xEDB88320U & (0U - (crc & 1U)));
		}
	}
	return ~crc;
}

int otaVectorsValid(uint32_t slot) {
	const uint32_t *vectors = (const uint32_t*) (uintptr_t) slot;
	uint32_t stack = vectors[0];
	uint32_t reset = vectors[1];
	return stack > SRAM_BASE && stack <= SRAM_BASE + 20U * 1024U && (stack & 3U) == 0
			&& (reset & 1U) != 0 && reset > slot && reset < slot + OTA_IMAGE_MAX_SIZE;
}

int otaImageValid(uint32_t slot) {
	const OtaTrailer *trailer = otaTrailer(slot);
	return trailer->magic == OTA_TRAILER_MAGIC && trailer->size > 8U && trailer->size <= OTA_IMAGE_MAX_SIZE
			&& otaVectorsValid(slot) && otaCrc32((const uint8_t*) (uintptr_t) slot, trailer->size) == trailer->crc;
}

static void unlock(void) {
	if (FLASH->CR & FLASH_CR_LOCK) {
		FLASH->KEYR = 0x45670123U;
		FLASH->KEYR = 0xCDEF89ABU;
	}
	FLASH->SR = FLASH_SR_EOP | FLASH_SR_PGERR | FLASH_SR_WRPRTERR;
}

static void waitReady(void) {
	while (FLASH->SR & FLASH_SR_BSY) {
	}
}

int otaFlashErasePage(uint32_t address) {
	waitReady();
	unlock();
	FLASH->CR |= FLASH_CR_PER;
	FLASH->AR = address;
	FLASH->CR |= FLASH_CR_STRT;
	waitReady();
	FLASH->CR &= ~FLASH_CR_PER;
	FLASH->CR |= FLASH_CR_LOCK;

	const uint32_t *word = (const uint32_t*) (uintptr_t) address;
	for (uint32_t i = 0; i < OTA_PAGE_SIZE / 4U; i++) {
		if (word[i] != 0xFFFFFFFFU) {
			return 0;
		}
	}
	return 1;
}

int otaFlashWrite(uint32_t address, const void *data, uint32_t length) {
	const uint8_t *source = data;

	waitReady();
	unlock();
	FLASH->CR |= FLASH_CR_PG;
	for (uint32_t i = 0; i < length; i += 2U) {
		*(volatile uint16_t*) (uintptr_t) (address + i) = (uint16_t) (source[i] | (source[i + 1U] << 8));
		waitReady();
	}
	FLASH->CR &= ~FLASH_CR_PG;
	FLASH->CR |= FLASH_CR_LOCK;

	return memcmp((const void*) (uintptr_t) address, data, length) == 0;
}

int otaFlashSetFlag(const uint16_t *flag) {
	const uint16_t value = OTA_FLAG_SET;
	return otaFlashWrite((uint32_t) (uintptr_t) flag, &value, sizeof(value));
}
