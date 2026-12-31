/*
 * Runs the real tamper.c and the generated interrupt handler for test_tamper.py. The switch
 * and the clock are simulated by the test, through a few made-up registers.
 */

#include "can_support.h"
#include "gpio.h"
#include "home_config.h"
#include "stm32f1xx_it.h"
#include "tamper.h"

#define PORT(offset) (*(volatile uint32_t*) (0x50000000U + (offset)))
#define PORT_ENABLED PORT(0x00)
#define PORT_SWITCH PORT(0x04)
#define PORT_DELAY PORT(0x08)
#define PORT_EDGE PORT(0x0C)
#define PORT_WAIT PORT(0x10)
#define PORT_SENT PORT(0x14)
#define PORT_DELETED PORT(0x18)

extern uint32_t _estack, _sbss, _ebss;
void Reset_Handler(void);

__attribute__((section(".isr_vector"), used))
static const uintptr_t vectors[] = { (uintptr_t) &_estack, (uintptr_t) Reset_Handler };

HomeConfig homeConfig;
static uint32_t notified;

GPIO_PinState HAL_GPIO_ReadPin(GPIO_TypeDef *port, uint16_t pin) {
	return port == TAMPER_GPIO_Port && pin == TAMPER_Pin && PORT_SWITCH ? GPIO_PIN_SET : GPIO_PIN_RESET;
}

void HAL_GPIO_EXTI_IRQHandler(uint16_t pin) {
	HAL_GPIO_EXTI_Callback(pin);
}

TaskHandle_t xTaskGetCurrentTaskHandle(void) {
	return (TaskHandle_t) 1;
}

void vTaskNotifyGiveFromISR(TaskHandle_t task, BaseType_t *woken) {
	if (task == (TaskHandle_t) 1) {
		notified = 1;
	}
}

static void handleEdges(void) {
	while (PORT_EDGE) {
		EXTI9_5_IRQHandler();
	}
}

osStatus osDelay(uint32_t milliseconds) {
	PORT_DELAY = milliseconds;
	handleEdges();
	return osOK;
}

uint32_t ulTaskNotifyTake(BaseType_t clear, TickType_t ticks) {
	if (!notified) {
		PORT_WAIT = ticks;
		handleEdges();
	}
	notified = 0;
	return 1;
}

void vTaskDelete(TaskHandle_t task) {
	PORT_DELETED = 1;
	for (;;) {
	}
}

void putCanMessageToQueue(uint32_t topic, uint8_t *data, uint8_t length, uint8_t RTR) {
	PORT_SENT = topic << 16 | length << 8 | data[0];
}

void Reset_Handler(void) {
	for (uint32_t *target = &_sbss; target < &_ebss;) {
		*target++ = 0;
	}
	EXTI9_5_IRQHandler();
	homeConfig.tamper = PORT_ENABLED;
	homeConfig.deviceLoaded = 1;
	EXTI9_5_IRQHandler();
	initTamper();
	processTamperEvents();
}
