/*
 * can_support.c
 *
 *  Created on: 2017.01.04.
 *      Author: Szbuli
 */

#include "can.h"
#include "can_support.h"
#include <stdlib.h>
#include "home_log.h"
#include "home_config.h"
#include "eeprom.h"
#include "relay.h"
#include "ota/ota.h"

#define SEND_TIMEOUT_MS 1000

osMessageQId canSendQueueHandle;
osMessageQId canReceiveQueueHandle;

CAN_TxHeaderTypeDef TxHeader;
CAN_RxHeaderTypeDef RxHeader;
uint8_t TxData[8];
uint8_t RxData[8];
uint32_t TxMailbox;

static volatile uint8_t busRecovered;

static HAL_StatusTypeDef startCan() {
	//filter for room specific
	CAN_FilterTypeDef sFilterConfig;
	sFilterConfig.FilterBank = 0;
	sFilterConfig.FilterMode = CAN_FILTERMODE_IDMASK;
	sFilterConfig.FilterScale = CAN_FILTERSCALE_32BIT;
	sFilterConfig.FilterIdHigh = (homeConfig.deviceId >> 13) & 0x7;
	sFilterConfig.FilterIdLow = (homeConfig.deviceId & 0x1FFF) << 3;
	//mask for roomId
	if (homeConfig.listenForDeviceIdMode != 0) {
		sFilterConfig.FilterMaskIdHigh = 0;
		sFilterConfig.FilterMaskIdLow = 0;
	} else {
		sFilterConfig.FilterMaskIdHigh = 0b0000000000000111;
		sFilterConfig.FilterMaskIdLow = 0b1111111111111000;
	}

	sFilterConfig.FilterFIFOAssignment = CAN_RX_FIFO0;
	sFilterConfig.FilterActivation = ENABLE;

	//filter for broadcast
	/*sFilterConfig.FilterBank = 1;
	 sFilterConfig.FilterIdHigh = 0x0000;
	 sFilterConfig.FilterIdLow = 0x0000;
	 if (HAL_CAN_ConfigFilter(&MY_CAN, &sFilterConfig) != HAL_OK) {
	 return HAL_ERROR;
	 }*/

	if (HAL_CAN_ConfigFilter(&MY_CAN, &sFilterConfig) != HAL_OK || HAL_CAN_Start(&MY_CAN) != HAL_OK
			|| HAL_CAN_ActivateNotification(&MY_CAN, CAN_IT_RX_FIFO0_MSG_PENDING) != HAL_OK) {
		home_error(CAN_INIT_FAILED);
		return HAL_ERROR;
	}
	return HAL_OK;
}

HAL_StatusTypeDef initCan(osMessageQId canSendQueueHandleArgument, osMessageQId canReceiveQueueHandleArgument) {

	canSendQueueHandle = canSendQueueHandleArgument;
	canReceiveQueueHandle = canReceiveQueueHandleArgument;

	if (canReceiveQueueHandle == NULL) {
		home_error(CAN_RX_QUEUE_CANNOT_BE_CREATED);
		/* Queue was not created and must not be used. */
		return HAL_ERROR;
	}
	if (canSendQueueHandle == NULL) {
		home_error(CAN_TX_QUEUE_CANNOT_BE_CREATED);
		/* Queue was not created and must not be used. */
		return HAL_ERROR;
	}

	//with extension id
	TxHeader.IDE = CAN_ID_EXT;
	TxHeader.TransmitGlobalTime = DISABLE;

	startCan();

	return HAL_OK;
}

static CAN_OBJECT wrapCanMessage(uint16_t topicId, uint8_t *dataArray, uint8_t dataLength, uint8_t RTR) {
	assert_param(dataLength <= 8);

	CAN_OBJECT canMessage = { .topicId = topicId, .DLC = dataLength, .RTR = RTR };
	for (uint8_t i = 0; i < dataLength; i++) {
		canMessage.data[i] = dataArray[i];
	}
	return canMessage;
}

void putCanMessageToQueue(uint32_t stdId, uint8_t *dataArray, uint8_t dataLength, uint8_t RTR) {
	CAN_OBJECT canMessage = wrapCanMessage(stdId, dataArray, dataLength, RTR);
	xQueueSend(canSendQueueHandle, &canMessage, (TickType_t ) 0);
}

void putCanMessageToQueueFromInterrupt(uint32_t stdId, uint8_t *dataArray, uint8_t dataLength, uint8_t RTR) {
	CAN_OBJECT canMessage = wrapCanMessage(stdId, dataArray, dataLength, RTR);
	/* We have not woken a task at the start of the ISR. */
	BaseType_t xHigherPriorityTaskWoken;
	xHigherPriorityTaskWoken = pdFALSE;

	if (xQueueSendFromISR(canSendQueueHandle, &canMessage, &xHigherPriorityTaskWoken) == errQUEUE_FULL) {
		home_error(CAN_TX_QUEUE_FULL);
	}

	/* If xHigherPriorityTaskWoken was set to true you
	 we should yield.  The actual macro used here is
	 port specific. */
	portYIELD_FROM_ISR(xHigherPriorityTaskWoken);
}

static int sendMessage(const CAN_OBJECT *message) {
	TxHeader.ExtId = (((uint32_t) message->topicId << 16) | homeConfig.deviceId);

	for (uint8_t i = 0; i < message->DLC; i++) {
		TxData[i] = message->data[i];
	}

	TxHeader.DLC = message->DLC;
	TxHeader.RTR = message->RTR;

	if (HAL_CAN_AddTxMessage(&MY_CAN, &TxHeader, TxData, &TxMailbox) != HAL_OK) {
		home_error(CAN_FAILED_TX);
		return 0;
	}

	for (uint16_t i = 0; i < SEND_TIMEOUT_MS; i++) {
		if (!HAL_CAN_IsTxMessagePending(&MY_CAN, TxMailbox)) {
			return 1;
		}
		osDelay(1);
	}
	HAL_CAN_AbortTxRequest(&MY_CAN, TxMailbox);
	return 0;
}

void sendCANMessageFromQueue() {
	if (canSendQueueHandle == NULL) {
		vTaskDelete(NULL);
	} else {
		CAN_OBJECT canObject;
		uint8_t busAvailable = 1;
		for (;;) {
			// the start fails while the bus is stuck
			if (HAL_CAN_GetState(&MY_CAN) != HAL_CAN_STATE_LISTENING
					&& (HAL_CAN_Init(&MY_CAN) != HAL_OK || startCan() != HAL_OK)) {
				xQueueReset(canSendQueueHandle);
				busAvailable = 0;
				osDelay(1000);
				continue;
			}
			if (xQueueReceive(canSendQueueHandle, &canObject, portMAX_DELAY)) {
				if (!sendMessage(&canObject)) {
					// old states must not arrive after the outage
					xQueueReset(canSendQueueHandle);
					busAvailable = 0;
				} else if (!busAvailable) {
					busAvailable = 1;
					busRecovered = 1;
				}
			}
		}
	}
}

uint8_t canBusRecovered() {
	uint8_t recovered = busRecovered;
	if (recovered) {
		busRecovered = 0;
	}
	return recovered;
}

void otaSendReply(const uint8_t *data, uint8_t length) {
	putCanMessageToQueue(RELAY_CONTROLLER_OTA_REPLY, (uint8_t*) data, length, CAN_RTR_DATA);
}

void otaRestart(void) {
	osDelay(100);
	HAL_NVIC_SystemReset();
}

void receiveCANMessageFromQueue() {
	if (canReceiveQueueHandle == NULL) {
		vTaskDelete(NULL);
	} else {
		RECEIVED_CAN_OBJECT receivedObject;
		for (;;) {
			if (xQueueReceive(canReceiveQueueHandle, &receivedObject, portMAX_DELAY)) {
				uint16_t typeId = receivedObject.id >> 16;
				//uint16_t homeId = receivedObject.id & 0xFFFF;

				if (homeConfig.listenForDeviceIdMode != 0) {
					if (typeId == RELAY_CONTROLLER_DEVICE_ID) {
						factoryReset();
						writeByteEEPROM(ADDRESS_DEVICE_ID_PART_0, receivedObject.data0);
						writeByteEEPROM(ADDRESS_DEVICE_ID_PART_1, receivedObject.data1);
						osDelay(100);
						HAL_NVIC_SystemReset();
					}
					continue;
				} else if (typeId == RELAY_CONTROLLER_OTA_COMMAND || typeId == RELAY_CONTROLLER_OTA_DATA) {
					const uint8_t data[8] = { receivedObject.data0, receivedObject.data1, receivedObject.data2, receivedObject.data3,
							receivedObject.data4, receivedObject.data5, receivedObject.data6, receivedObject.data7 };
					otaHandleMessage(typeId, data, receivedObject.DLC);
				} else if (typeId == RELAY_CONTROLLER_FACTORY_RESET) {
					factoryReset();
					osDelay(100);
					HAL_NVIC_SystemReset();
				} else if (typeId == RELAY_CONTROLLER_CONFIGURE_TAMPER) {
					configureTamper(receivedObject.data0);
				} else if (typeId == RELAY_CONTROLLER_CONFIGURE_HEARTBEAT) {
					configureHeartbeat(receivedObject.data0);
				} else if (typeId == RELAY_CONTROLLER_SET_RELAY_1 || typeId == RELAY_CONTROLLER_SET_RELAY_2
						|| typeId == RELAY_CONTROLLER_SET_RELAY_3 || typeId == RELAY_CONTROLLER_SET_RELAY_4
						|| typeId == RELAY_CONTROLLER_SET_RELAY_5) {
					handleRelayEvent(typeId, receivedObject.data0);
				}
			}
		}
	}
}

void HAL_CAN_RxFifo0MsgPendingCallback(CAN_HandleTypeDef *hcan) {
	/* Receive */

	if (HAL_CAN_GetRxMessage(hcan, CAN_RX_FIFO0, &RxHeader, RxData) != HAL_OK) {
		home_error(CAN_FAILED_RX);
	}

	RECEIVED_CAN_OBJECT receivedObject;
	receivedObject.id = RxHeader.ExtId;
	receivedObject.data0 = RxData[0];
	receivedObject.data1 = RxData[1];
	receivedObject.data2 = RxData[2];
	receivedObject.data3 = RxData[3];
	receivedObject.data4 = RxData[4];
	receivedObject.data5 = RxData[5];
	receivedObject.data6 = RxData[6];
	receivedObject.data7 = RxData[7];

	receivedObject.RTR = RxHeader.RTR;
	receivedObject.DLC = RxHeader.DLC;

	BaseType_t xHigherPriorityTaskWoken;
	xHigherPriorityTaskWoken = pdFALSE;

	if (xQueueSendFromISR(canReceiveQueueHandle, &receivedObject, &xHigherPriorityTaskWoken) == errQUEUE_FULL) {
		home_error(CAN_RX_QUEUE_FULL);
	}

	/* If xHigherPriorityTaskWoken was set to true you
	 we should yield.  The actual macro used here is
	 port specific. */
	portYIELD_FROM_ISR(xHigherPriorityTaskWoken);
}

