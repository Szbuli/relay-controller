/*
 * Runs the real sendCANMessageFromQueue() for test_can_send.py. The queue, the clock and the
 * CAN peripheral are simulated by the test, through a few made-up registers.
 */

#include "can.h"
#include "can_support.h"
#include "home_config.h"

#define PORT(offset) (*(volatile uint32_t*) (0x50000000U + (offset)))
#define PORT_QUEUE_LENGTH PORT(0x00)
#define PORT_QUEUE_TOPIC PORT(0x04)
#define PORT_QUEUE_VALUE PORT(0x08)
#define PORT_QUEUE_RESET PORT(0x0C)
#define PORT_DELAY PORT(0x10)
#define PORT_CAN_ID PORT(0x14)
#define PORT_CAN_VALUE PORT(0x18)
#define PORT_CAN_FREE PORT(0x1C)
#define PORT_CAN_ABORT PORT(0x20)
#define PORT_START PORT(0x24)
#define PORT_RECOVERED PORT(0x28)

extern uint32_t _estack, _sbss, _ebss;
void Reset_Handler(void);

__attribute__((section(".isr_vector"), used))
static const uintptr_t vectors[] = { (uintptr_t) &_estack, (uintptr_t) Reset_Handler };

CAN_HandleTypeDef hcan;
HomeConfig homeConfig;

BaseType_t xQueueReceive(QueueHandle_t queue, void *buffer, TickType_t ticks) {
	if (canBusRecovered()) {
		PORT_RECOVERED = 1;
	}
	while (PORT_QUEUE_LENGTH == 0) {
		PORT_DELAY = 1;
	}
	CAN_OBJECT *message = buffer;
	*message = (CAN_OBJECT) { .topicId = PORT_QUEUE_TOPIC, .DLC = 1, .RTR = CAN_RTR_DATA };
	message->data[0] = PORT_QUEUE_VALUE;
	return pdTRUE;
}

BaseType_t xQueueGenericReset(QueueHandle_t queue, BaseType_t newQueue) {
	PORT_QUEUE_RESET = 1;
	return pdPASS;
}

osStatus osDelay(uint32_t milliseconds) {
	PORT_DELAY = milliseconds;
	return osOK;
}

void vTaskDelete(TaskHandle_t task) {
	for (;;) {
	}
}

HAL_StatusTypeDef HAL_CAN_Init(CAN_HandleTypeDef *handle) {
	handle->State = HAL_CAN_STATE_READY;
	return HAL_OK;
}

HAL_StatusTypeDef HAL_CAN_ConfigFilter(CAN_HandleTypeDef *handle, const CAN_FilterTypeDef *filter) {
	return handle->State == HAL_CAN_STATE_READY ? HAL_OK : HAL_ERROR;
}

HAL_StatusTypeDef HAL_CAN_Start(CAN_HandleTypeDef *handle) {
	if (handle->State != HAL_CAN_STATE_READY) {
		return HAL_ERROR;
	}
	handle->State = PORT_START ? HAL_CAN_STATE_LISTENING : HAL_CAN_STATE_ERROR;
	return handle->State == HAL_CAN_STATE_LISTENING ? HAL_OK : HAL_ERROR;
}

HAL_StatusTypeDef HAL_CAN_ActivateNotification(CAN_HandleTypeDef *handle, uint32_t interrupts) {
	return handle->State == HAL_CAN_STATE_LISTENING ? HAL_OK : HAL_ERROR;
}

HAL_CAN_StateTypeDef HAL_CAN_GetState(const CAN_HandleTypeDef *handle) {
	return handle->State;
}

uint32_t HAL_CAN_IsTxMessagePending(const CAN_HandleTypeDef *handle, uint32_t mailboxes) {
	return (PORT_CAN_FREE & mailboxes) != mailboxes;
}

HAL_StatusTypeDef HAL_CAN_AddTxMessage(CAN_HandleTypeDef *handle, const CAN_TxHeaderTypeDef *header, const uint8_t data[],
		uint32_t *mailbox) {
	uint32_t free = PORT_CAN_FREE;
	if (free == 0 || handle->State != HAL_CAN_STATE_LISTENING) {
		return HAL_ERROR;
	}
	*mailbox = free & -free;
	PORT_CAN_VALUE = data[0];
	PORT_CAN_ID = header->ExtId;
	return HAL_OK;
}

HAL_StatusTypeDef HAL_CAN_AbortTxRequest(CAN_HandleTypeDef *handle, uint32_t mailboxes) {
	PORT_CAN_ABORT = mailboxes;
	return HAL_OK;
}

void home_error(uint16_t errorCode) {
}

void Reset_Handler(void) {
	for (uint32_t *target = &_sbss; target < &_ebss;) {
		*target++ = 0;
	}
	homeConfig.deviceId = 5;
	HAL_CAN_Init(&hcan);
	initCan((osMessageQId) 1, (osMessageQId) 1);
	sendCANMessageFromQueue();
}
