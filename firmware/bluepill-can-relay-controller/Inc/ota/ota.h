#ifndef OTA_OTA_H_
#define OTA_OTA_H_

#include <stdint.h>

void otaHandleMessage(uint16_t topicId, const uint8_t *data, uint8_t length);
int otaTrialExpired(uint32_t uptimeMs);

/* Implemented in can_support.c */
void otaSendReply(const uint8_t *data, uint8_t length);
void otaRestart(void);

#endif /* OTA_OTA_H_ */
