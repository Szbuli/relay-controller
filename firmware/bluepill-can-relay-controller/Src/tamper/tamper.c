/*
 * tamper.c
 *
 *  Created on: 2020.05.13.
 *      Author: Szbuli
 */

#include "gpio.h"
#include "can_support.h"
#include "tamper.h"
#include "home_config.h"

TaskHandle_t switchTask = NULL;

void HAL_GPIO_EXTI_Callback(uint16_t GPIO_Pin) {
	if (homeConfig.deviceLoaded != 1 || homeConfig.tamper == 0) { // TODO might be better to disable interrupt
		return;
	}

	if (GPIO_Pin == TAMPER_Pin && switchTask != NULL) {
		BaseType_t xHigherPriorityTaskWoken = pdFALSE;
		vTaskNotifyGiveFromISR(switchTask, &xHigherPriorityTaskWoken);
		portYIELD_FROM_ISR(xHigherPriorityTaskWoken);
	}
}

HAL_StatusTypeDef initTamper() {

	switchTask = xTaskGetCurrentTaskHandle();

	return HAL_OK;
}

void processTamperEvents() {
	if (homeConfig.tamper == 0) {
		vTaskDelete(NULL);
	}
	for (;;) {
		osDelay(debounceTimeMs);

		// the switch is closed while the box is closed, so a cut wire counts as tampering
		uint8_t tampered = HAL_GPIO_ReadPin(TAMPER_GPIO_Port, TAMPER_Pin) == GPIO_PIN_RESET;
		putCanMessageToQueue(RELAY_CONTROLLER_TAMPER, &tampered, 1, CAN_RTR_DATA);

		//send state every 60 sec even if it is the same
		ulTaskNotifyTake( pdTRUE, pdMS_TO_TICKS(60000));
	}
}
