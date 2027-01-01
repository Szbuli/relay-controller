/*
 * 0x08000000   4 KB  bootloader
 * 0x08001000  30 KB  slot A
 * 0x08008800  30 KB  slot B
 *
 * firmware/tools/build.py, slot.ld and bootloader.ld repeat these numbers.
 */

#ifndef OTA_OTA_FLASH_H_
#define OTA_OTA_FLASH_H_

#include <stdint.h>

#define OTA_PAGE_SIZE 1024U
#define OTA_SLOT_A 0x08001000U
#define OTA_SLOT_B 0x08008800U
#define OTA_SLOT_SIZE (30U * 1024U)
#define OTA_TRAILER_SIZE 32U
#define OTA_IMAGE_MAX_SIZE (OTA_SLOT_SIZE - OTA_TRAILER_SIZE)

#define OTA_TRAILER_MAGIC 0x3141544FU
#define OTA_FLAG_CLEAR 0xFFFFU
#define OTA_FLAG_SET 0x0000U

typedef struct {
	uint32_t magic;
	uint32_t size;
	uint32_t crc;
	uint32_t sequence;
	uint16_t tried;
	uint16_t confirmed;
	uint32_t reserved[3];
} OtaTrailer;

static inline const OtaTrailer* otaTrailer(uint32_t slot) {
	return (const OtaTrailer*) (uintptr_t) (slot + OTA_IMAGE_MAX_SIZE);
}

uint32_t otaCrc32(const uint8_t *data, uint32_t length);

int otaVectorsValid(uint32_t slot);
int otaImageValid(uint32_t slot);

/* Return 1 on success. Addresses and lengths must be even. */
int otaFlashErasePage(uint32_t address);
int otaFlashWrite(uint32_t address, const void *data, uint32_t length);
int otaFlashSetFlag(const uint16_t *flag);

#endif /* OTA_OTA_FLASH_H_ */
