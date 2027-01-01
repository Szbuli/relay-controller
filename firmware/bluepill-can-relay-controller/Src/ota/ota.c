/* The protocol is described in firmware/OTA.md */

#include "ota/ota.h"
#include "ota/ota_flash.h"
#include "can-ids.h"
#include "home_config.h"
#include <string.h>

#define COMMAND_INFO 1
#define COMMAND_BEGIN 2
#define COMMAND_RESYNC 3
#define COMMAND_END 4
#define COMMAND_RESTART 5
#define COMMAND_CONFIRM 6
#define REPLY_BLOCK 16

#define STATUS_OK 0
#define STATUS_WRONG_DEVICE_TYPE 1
#define STATUS_WRONG_SIZE 2
#define STATUS_NOT_CONFIRMED 3
#define STATUS_NOT_STARTED 4
#define STATUS_FLASH_ERROR 5
#define STATUS_WRONG_IMAGE 6

#define BLOCK_SIZE 256U
#define TRIAL_TIME_MS 90000U

static uint8_t block[BLOCK_SIZE] __attribute__((aligned(4)));
static uint16_t blockLength;
static uint8_t nextFrame;

static uint8_t receiving;
static uint32_t imageSize;
static uint32_t imageCrc;
static uint32_t offset;

// from slot.ld: linking with the generated script fails instead of overwriting the bootloader
extern const uint8_t __slot_start__[];

static uint32_t runningSlot(void) {
	return (uint32_t) (uintptr_t) __slot_start__;
}

static uint32_t otherSlot(void) {
	return runningSlot() == OTA_SLOT_A ? OTA_SLOT_B : OTA_SLOT_A;
}

/* A firmware flashed from the IDE has no trailer, and is not on trial */
static int onTrial(void) {
	const OtaTrailer *trailer = otaTrailer(runningSlot());
	return trailer->magic == OTA_TRAILER_MAGIC && trailer->confirmed == OTA_FLAG_CLEAR;
}

int otaTrialExpired(uint32_t uptimeMs) {
	return uptimeMs > TRIAL_TIME_MS && onTrial();
}

static void reply(uint8_t command, uint8_t status) {
	uint8_t data[] = { command, status };
	otaSendReply(data, sizeof(data));
}

static void replyOffset(uint8_t command, uint8_t status) {
	uint8_t data[] = { command, status, offset & 0xFF, offset >> 8 };
	otaSendReply(data, sizeof(data));
}

static void startBlock(void) {
	blockLength = 0;
	nextFrame = 0;
}

static void sendInfo(void) {
	uint8_t data[] = { COMMAND_INFO, STATUS_OK, DEVICE_TYPE_ID_RELAY_CONTROLLER, runningSlot() == OTA_SLOT_A ? 0 : 1,
			onTrial() ? 1 : 0, VERSION_MAJOR, VERSION_MINOR, VERSION_PATCH };
	otaSendReply(data, sizeof(data));
}

static uint8_t begin(const uint8_t *data, uint8_t length) {
	receiving = 0;

	if (length != 8 || data[1] != DEVICE_TYPE_ID_RELAY_CONTROLLER) {
		return STATUS_WRONG_DEVICE_TYPE;
	}
	if (onTrial()) {
		// the other slot holds the firmware to return to
		return STATUS_NOT_CONFIRMED;
	}
	uint32_t size = data[2] | (data[3] << 8);
	if (size <= 8U || size > OTA_IMAGE_MAX_SIZE || (size & 1U) != 0) {
		return STATUS_WRONG_SIZE;
	}
	// erase the trailer first, so that a half written slot is never valid
	if (!otaFlashErasePage(otherSlot() + OTA_SLOT_SIZE - OTA_PAGE_SIZE)) {
		return STATUS_FLASH_ERROR;
	}

	imageSize = size;
	imageCrc = data[4] | (data[5] << 8) | (data[6] << 16) | ((uint32_t) data[7] << 24);
	offset = 0;
	startBlock();
	receiving = 1;
	return STATUS_OK;
}

static void receiveData(const uint8_t *data, uint8_t length) {
	// after a lost frame the uploader gets no reply, and sends RESYNC
	if (!receiving || length < 2 || data[0] != nextFrame) {
		return;
	}
	uint32_t expected = imageSize - offset;
	if (expected > BLOCK_SIZE) {
		expected = BLOCK_SIZE;
	}
	uint8_t count = length - 1;
	if (blockLength + count > expected) {
		return;
	}
	memcpy(&block[blockLength], &data[1], count);
	blockLength += count;
	nextFrame++;
	if (blockLength < expected) {
		return;
	}

	uint32_t address = otherSlot() + offset;
	int ok = 1;
	if (address % OTA_PAGE_SIZE == 0 && address != otherSlot() + OTA_SLOT_SIZE - OTA_PAGE_SIZE) {
		ok = otaFlashErasePage(address);
	}
	if (!ok || !otaFlashWrite(address, block, expected)) {
		receiving = 0;
		reply(REPLY_BLOCK, STATUS_FLASH_ERROR);
		return;
	}
	offset += expected;
	startBlock();
	replyOffset(REPLY_BLOCK, STATUS_OK);
}

static uint8_t end(void) {
	uint32_t slot = otherSlot();

	// the reply to an earlier END may have been lost
	if (!receiving) {
		return imageSize != 0 && offset == imageSize && otaImageValid(slot) ? STATUS_OK : STATUS_NOT_STARTED;
	}
	if (offset != imageSize) {
		return STATUS_WRONG_SIZE;
	}
	receiving = 0;
	if (!otaVectorsValid(slot) || otaCrc32((const uint8_t*) (uintptr_t) slot, imageSize) != imageCrc) {
		return STATUS_WRONG_IMAGE;
	}

	const OtaTrailer *running = otaTrailer(runningSlot());
	OtaTrailer trailer;
	memset(&trailer, 0xFF, sizeof(trailer));
	trailer.magic = OTA_TRAILER_MAGIC;
	trailer.size = imageSize;
	trailer.crc = imageCrc;
	trailer.sequence = running->magic == OTA_TRAILER_MAGIC ? running->sequence + 1U : 1U;

	// the magic goes last: without it the trailer is not valid
	uint32_t address = (uint32_t) (uintptr_t) otaTrailer(slot);
	if (!otaFlashWrite(address + 4U, &trailer.size, 12U) || !otaFlashWrite(address, &trailer.magic, 4U)) {
		return STATUS_FLASH_ERROR;
	}
	return STATUS_OK;
}

static uint8_t confirm(void) {
	if (onTrial() && !otaFlashSetFlag(&otaTrailer(runningSlot())->confirmed)) {
		return STATUS_FLASH_ERROR;
	}
	return STATUS_OK;
}

void otaHandleMessage(uint16_t topicId, const uint8_t *data, uint8_t length) {
	if (topicId == RELAY_CONTROLLER_OTA_DATA) {
		receiveData(data, length);
		return;
	}
	if (length == 0) {
		return;
	}

	switch (data[0]) {
	case COMMAND_INFO:
		sendInfo();
		break;
	case COMMAND_BEGIN:
		reply(COMMAND_BEGIN, begin(data, length));
		break;
	case COMMAND_RESYNC:
		startBlock();
		replyOffset(COMMAND_RESYNC, receiving ? STATUS_OK : STATUS_NOT_STARTED);
		break;
	case COMMAND_END:
		reply(COMMAND_END, end());
		break;
	case COMMAND_RESTART:
		reply(COMMAND_RESTART, STATUS_OK);
		otaRestart();
		break;
	case COMMAND_CONFIRM:
		reply(COMMAND_CONFIRM, confirm());
		break;
	default:
		break;
	}
}
