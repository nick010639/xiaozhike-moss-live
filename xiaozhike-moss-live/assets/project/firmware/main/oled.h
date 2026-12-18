#pragma once

#include <stdbool.h>

#ifdef __cplusplus
extern "C" {
#endif

void oled_start(void);
void oled_note_playback(void);
bool oled_has_frame(void);

#ifdef __cplusplus
}
#endif
