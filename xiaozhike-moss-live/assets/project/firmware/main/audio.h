#pragma once
#include <stdint.h>
#include <stdbool.h>
#define FRAME 160
// Little-endian wire layout. end_sample is the cumulative valid PCM count in this chunk.
typedef struct { uint32_t epoch, chunk, end_sample; int16_t pcm[FRAME]; } Render;
typedef struct { uint32_t sequence; Render rendered; int16_t mic[FRAME]; } Capture;
_Static_assert(sizeof(Render)==332 && sizeof(Capture)==656, "wire layout");
void audio_start(void);
void audio_stop(void);
bool audio_render(const Render *frame);
bool audio_capture(Capture *out);
