#include "audio.h"
#include <string.h>
#include "driver/i2s_std.h"
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"

#define DESCRIPTORS 3
typedef struct { uint32_t seq; int16_t pcm[FRAME]; } MicBlock;
typedef struct { uint32_t seq; Render audio; } PlayedBlock;
typedef struct { void *dma; uint32_t epoch, chunk, end; } Slot;
static Slot slots[DESCRIPTORS];
static QueueHandle_t mic_queue, played_queue, pending;
static i2s_chan_handle_t tx, rx;
static uint32_t rx_seq, tx_seq;
static volatile uint32_t epoch;
static volatile bool fault;

static bool received(i2s_chan_handle_t handle, i2s_event_data_t *event, void *ctx) {
    if (event->size != FRAME * 8) { fault = true; return false; }
    const int32_t *stereo = event->dma_buf;
    MicBlock block = {.seq = rx_seq++};
    for (int i=0; i<FRAME; ++i) block.pcm[i] = stereo[2*i] >> 16;
    BaseType_t wake = pdFALSE;
    if (!xQueueSendFromISR(mic_queue, &block, &wake)) fault = true;
    return wake;
}

static bool sent(i2s_chan_handle_t handle, i2s_event_data_t *event, void *ctx) {
    if (event->size != FRAME * 8) { fault = true; return false; }
    int32_t *stereo = event->dma_buf;
    Slot *slot = NULL;
    for (int i=0; i<DESCRIPTORS; ++i) {
        if (!slots[i].dma || slots[i].dma == stereo) { slot = &slots[i]; break; }
    }
    if (!slot) { fault = true; return false; }
    slot->dma = stereo;
    PlayedBlock done = {.seq = tx_seq++, .audio = {
        .epoch = slot->epoch, .chunk = slot->chunk, .end_sample = slot->end}};
    for (int i=0; i<FRAME; ++i) done.audio.pcm[i] = stereo[2*i] >> 16;
    BaseType_t wake = pdFALSE;
    if (!xQueueSendFromISR(played_queue, &done, &wake)) fault = true;
    Render next;
    if (!xQueueReceiveFromISR(pending, &next, &wake) || next.epoch != epoch) {
        memset(&next, 0, sizeof(next));
        next.epoch = epoch;
    }
    slot->epoch = next.epoch;
    slot->chunk = next.chunk;
    slot->end = next.end_sample;
    for (int i=0; i<FRAME; ++i) {
        stereo[2*i] = stereo[2*i+1] = (int32_t)next.pcm[i] * 65536;
    }
    return wake;
}

void audio_start(void) {
    if (!mic_queue) {
        mic_queue = xQueueCreate(24, sizeof(MicBlock));
        played_queue = xQueueCreate(24, sizeof(PlayedBlock));
        pending = xQueueCreate(16, sizeof(Render));
        configASSERT(mic_queue && played_queue && pending);
    }
    xQueueReset(mic_queue); xQueueReset(played_queue); xQueueReset(pending);
    memset(slots, 0, sizeof(slots));
    fault = false; epoch = 1; rx_seq = tx_seq = 0;
    i2s_chan_config_t chan = I2S_CHANNEL_DEFAULT_CONFIG(I2S_NUM_0, I2S_ROLE_MASTER);
    chan.dma_desc_num = DESCRIPTORS; chan.dma_frame_num = FRAME;
    ESP_ERROR_CHECK(i2s_new_channel(&chan, &tx, &rx));
    i2s_std_config_t cfg = {
        .clk_cfg = I2S_STD_CLK_DEFAULT_CONFIG(16000),
        .slot_cfg = I2S_STD_PHILIPS_SLOT_DEFAULT_CONFIG(I2S_DATA_BIT_WIDTH_32BIT, I2S_SLOT_MODE_STEREO),
        .gpio_cfg = {.mclk=I2S_GPIO_UNUSED, .bclk=GPIO_NUM_7, .ws=GPIO_NUM_10,
                     .dout=GPIO_NUM_21, .din=GPIO_NUM_20},
    };
    ESP_ERROR_CHECK(i2s_channel_init_std_mode(tx,&cfg));
    ESP_ERROR_CHECK(i2s_channel_init_std_mode(rx,&cfg));
    i2s_event_callbacks_t tx_cb={.on_sent=sent}, rx_cb={.on_recv=received};
    ESP_ERROR_CHECK(i2s_channel_register_event_callback(tx,&tx_cb,NULL));
    ESP_ERROR_CHECK(i2s_channel_register_event_callback(rx,&rx_cb,NULL));
    ESP_ERROR_CHECK(i2s_channel_enable(rx));
    ESP_ERROR_CHECK(i2s_channel_enable(tx));
}

bool audio_render(const Render *frame) {
    if (!frame->chunk) {
        if (frame->epoch <= epoch) return false;
        xQueueReset(pending);
        epoch = frame->epoch;
        return true;
    }
    return frame->epoch == epoch && xQueueSend(pending, frame, 0) == pdTRUE;
}

bool audio_capture(Capture *out) {
    PlayedBlock played;
    MicBlock mic;
    if (fault || !xQueueReceive(mic_queue,&mic,pdMS_TO_TICKS(500)) ||
        !xQueueReceive(played_queue,&played,pdMS_TO_TICKS(500)) || mic.seq != played.seq) return false;
    out->sequence = mic.seq;
    out->rendered = played.audio;
    memcpy(out->mic, mic.pcm, sizeof(out->mic));
    return true;
}

void audio_stop(void) {
    i2s_channel_disable(tx); i2s_channel_disable(rx);
    i2s_del_channel(tx); i2s_del_channel(rx);
}
