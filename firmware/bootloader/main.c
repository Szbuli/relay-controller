#include "stm32f1xx.h"
#include "ota/ota_flash.h"

extern uint32_t _estack, _sidata, _sdata, _edata, _sbss, _ebss;

void Reset_Handler(void);
static void halt(void);

__attribute__((section(".isr_vector"), used))
static const uintptr_t vectors[] = { (uintptr_t) &_estack, (uintptr_t) Reset_Handler, (uintptr_t) halt,
		(uintptr_t) halt, (uintptr_t) halt, (uintptr_t) halt, (uintptr_t) halt };

static void halt(void) {
	for (;;) {
	}
}

static int confirmed(uint32_t slot) {
	return otaTrailer(slot)->confirmed != OTA_FLAG_CLEAR;
}

static int startable(uint32_t slot) {
	return confirmed(slot) || otaTrailer(slot)->tried == OTA_FLAG_CLEAR;
}

static uint32_t selectSlot(void) {
	int validA = otaImageValid(OTA_SLOT_A);
	int validB = otaImageValid(OTA_SLOT_B);

	if (validA && validB) {
		int startableA = startable(OTA_SLOT_A);
		int startableB = startable(OTA_SLOT_B);
		if (startableA != startableB) {
			return startableA ? OTA_SLOT_A : OTA_SLOT_B;
		}
		return otaTrailer(OTA_SLOT_A)->sequence > otaTrailer(OTA_SLOT_B)->sequence ? OTA_SLOT_A : OTA_SLOT_B;
	}
	if (validA) {
		return OTA_SLOT_A;
	}
	if (validB && startable(OTA_SLOT_B)) {
		return OTA_SLOT_B;
	}
	// flashed from the IDE, without a valid trailer
	if (otaVectorsValid(OTA_SLOT_A)) {
		return OTA_SLOT_A;
	}
	// nothing to return to, so start it even if it failed its trial
	return validB ? OTA_SLOT_B : 0;
}

static uint32_t previousSlot(uint32_t slot) {
	uint32_t other = slot == OTA_SLOT_A ? OTA_SLOT_B : OTA_SLOT_A;
	if (otaImageValid(other) && startable(other)) {
		return other;
	}
	return otaVectorsValid(OTA_SLOT_A) ? OTA_SLOT_A : slot;
}

/* About 26 seconds, 17 to 35 with the tolerance of the internal oscillator */
static void startWatchdog(void) {
	DBGMCU->CR |= DBGMCU_CR_DBG_IWDG_STOP;
	IWDG->KR = 0xCCCC;
	IWDG->KR = 0x5555;
	IWDG->PR = 6;
	IWDG->RLR = 0xFFF;
	while (IWDG->SR != 0) {
	}
	IWDG->KR = 0xAAAA;
}

__attribute__((naked, noreturn))
static void jump(uint32_t stack __attribute__((unused)), uint32_t reset __attribute__((unused))) {
	__asm volatile("msr msp, r0\n bx r1\n");
}

void Reset_Handler(void) {
	uint32_t *source = &_sidata;
	for (uint32_t *target = &_sdata; target < &_edata;) {
		*target++ = *source++;
	}
	for (uint32_t *target = &_sbss; target < &_ebss;) {
		*target++ = 0;
	}

	uint32_t slot = selectSlot();
	if (slot == 0) {
		halt();
	}
	startWatchdog();

	const OtaTrailer *trailer = otaTrailer(slot);
	if (trailer->magic == OTA_TRAILER_MAGIC && !confirmed(slot) && trailer->tried == OTA_FLAG_CLEAR
			&& !otaFlashSetFlag(&trailer->tried)) {
		slot = previousSlot(slot);
	}

	SCB->VTOR = slot;
	const uint32_t *application = (const uint32_t*) (uintptr_t) slot;
	jump(application[0], application[1]);
}
