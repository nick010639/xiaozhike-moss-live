#include "audio.h"
#include "oled.h"
#include <errno.h>
#include <stdlib.h>
#include <string.h>
#include "driver/usb_serial_jtag.h"
#include "esp_event.h"
#include "esp_log.h"
#include "esp_netif.h"
#include "esp_system.h"
#include "esp_random.h"
#include "esp_wifi.h"
#include "freertos/FreeRTOS.h"
#include "freertos/event_groups.h"
#include "freertos/task.h"
#include "lwip/sockets.h"
#include "psa/crypto.h"
#include <unistd.h>
#include "nvs.h"
#include "nvs_flash.h"
#if CONFIG_IDF_TARGET_ESP32C3
void follow_quiet(void);
void follow_start(void);
#endif

#define PORT 48732
typedef struct { char ssid[33], pass[65], host[16]; uint8_t secret[32]; } Config;
static EventGroupHandle_t network;
static Config cfg;
static void say(const char *s) {
    usb_serial_jtag_write_bytes(s, strlen(s), pdMS_TO_TICKS(25));
}
static int nibble(char c) {
    if (c >= '0' && c <= '9') return c-'0';
    if (c >= 'a' && c <= 'f') return c-'a'+10;
    return -1;
}
static bool save_config(char *line) {
    Config next = {0};
    if (strlen(line) != 5+2*sizeof(next) || memcmp(line,"CFG1 ",5)) return false;
    for (size_t i=0; i<sizeof(next); i++) {
        int a=nibble(line[5+i*2]), b=nibble(line[6+i*2]);
        if (a<0 || b<0) return false;
        ((unsigned char *)&next)[i]=(a<<4)|b;
    }
    if (!next.ssid[0] || next.ssid[32] || next.pass[64] || next.host[15] ||
        inet_addr(next.host)==INADDR_NONE) return false;
    nvs_handle_t n;
    if (nvs_open("moss_demo",NVS_READWRITE,&n)!=ESP_OK) return false;
    bool ok=nvs_set_blob(n,"config",&next,sizeof(next))==ESP_OK && nvs_commit(n)==ESP_OK;
    nvs_close(n);
    return ok;
}
static void provision(void *arg) {
    char line[330];
    size_t used=0;
    for (;;) {
        char c;
        if (usb_serial_jtag_read_bytes(&c,1,pdMS_TO_TICKS(150)) != 1) continue;
        if (c=='\r') continue;
        if (c!='\n') {
            if (used+1 < sizeof(line)) line[used++]=c;
            continue;
        }
        line[used]=0;
        if (!strcmp(line,"MOSS?")) say("PAPERBOT-MOSS/1\n");
        else if (!strcmp(line,"PROFILE?")) say("PAPERBOT-PROFILE/" PAPERBOT_PROFILE "\n");
#if CONFIG_IDF_TARGET_ESP32C3
        else if (!strcmp(line,"FOLLOW?")) say("PAPERBOT-FOLLOW/1\n");
#endif
        else if (!strcmp(line,"OLED?")) say(oled_has_frame() ? "PAPERBOT-OLED/ready\n" : "PAPERBOT-OLED/waiting\n");
        else if (save_config(line)) {
            say("SAVED\n"); vTaskDelay(pdMS_TO_TICKS(300)); esp_restart();
        }
        memset(line,0,sizeof(line)); used=0;
    }
}
static void wifi_event(void *arg, esp_event_base_t base, int32_t id, void *data) {
    if (base==IP_EVENT && id==IP_EVENT_STA_GOT_IP) xEventGroupSetBits(network,1);
    else if (base==WIFI_EVENT && id==WIFI_EVENT_STA_DISCONNECTED) {
        const wifi_event_sta_disconnected_t *disconnect=data;
        ESP_LOGW("paperbot", "Wi-Fi disconnected (reason %u)", (unsigned)disconnect->reason);
        xEventGroupClearBits(network,1);
        esp_wifi_connect();
    }
}
static bool transfer(int fd, void *buf, size_t n, bool writing) {
    char *ptr=buf;
    while (n) {
        int count=writing ? send(fd,ptr,n,0) : recv(fd,ptr,n,0);
        if (count<=0) return false;
        ptr+=count; n-=count;
    }
    return true;
}
static bool authenticate(int fd) {
    uint8_t msg[65], expected[32], proof[32];
    if (!transfer(fd,msg+1,32,false)) return false;
    esp_fill_random(msg+33,32);
    psa_key_attributes_t attr=PSA_KEY_ATTRIBUTES_INIT;
    psa_key_id_t key;
    psa_algorithm_t alg=PSA_ALG_HMAC(PSA_ALG_SHA_256);
    size_t len=0;
    psa_set_key_usage_flags(&attr,PSA_KEY_USAGE_SIGN_MESSAGE);
    psa_set_key_algorithm(&attr,alg);
    psa_set_key_type(&attr,PSA_KEY_TYPE_HMAC);
    if (psa_crypto_init()!=PSA_SUCCESS ||
        psa_import_key(&attr,cfg.secret,sizeof(cfg.secret),&key)!=PSA_SUCCESS) return false;
    msg[0]=PAPERBOT_ROLE;
    bool ok=psa_mac_compute(key,alg,msg,sizeof(msg),proof,sizeof(proof),&len)==PSA_SUCCESS;
    msg[0]='S';
    ok=ok && psa_mac_compute(key,alg,msg,sizeof(msg),expected,sizeof(expected),&len)==PSA_SUCCESS;
    psa_destroy_key(key);
    if (!ok || !transfer(fd,msg+33,32,true) || !transfer(fd,proof,32,true) ||
        !transfer(fd,proof,32,false)) return false;
    unsigned mismatch=0;
    for (int i=0;i<32;i++) mismatch|=expected[i]^proof[i];
    return mismatch==0;
}
static void dialogue(int fd) {
    Render frame;
    size_t used=0;
    Capture cap;
    audio_start();
    for (;;) {
        // Keep partial TCP frames across reads. Commands are bounded by the host credit window.
        while (true) {
            int n=recv(fd,(char *)&frame+used,sizeof(frame)-used,MSG_DONTWAIT);
            if (n<0 && (errno==EAGAIN || errno==EWOULDBLOCK)) break;
            if (n<=0) goto finish;
            used+=n;
            if (used==sizeof(frame)) {
                if (!audio_render(&frame)) goto finish;
                used=0;
            }
        }
        if (!audio_capture(&cap)) break;
        if (cap.rendered.chunk) oled_note_playback();
        if (!transfer(fd,&cap,sizeof(cap),true)) break;
    }
finish:
    audio_stop();
}
void app_main(void) {
#if CONFIG_IDF_TARGET_ESP32C3
    follow_quiet();
#endif
    oled_start();
    ESP_ERROR_CHECK(nvs_flash_init());
    usb_serial_jtag_driver_config_t usb=USB_SERIAL_JTAG_DRIVER_CONFIG_DEFAULT();
    ESP_ERROR_CHECK(usb_serial_jtag_driver_install(&usb));
    xTaskCreate(provision,"setup",4096,NULL,4,NULL);
    nvs_handle_t n;
    if (nvs_open("moss_demo",NVS_READONLY,&n)!=ESP_OK) return;
    size_t size=sizeof(cfg);
    esp_err_t err=nvs_get_blob(n,"config",&cfg,&size);
    nvs_close(n);
    if (err!=ESP_OK || size!=sizeof(cfg)) return;
#if CONFIG_IDF_TARGET_ESP32C3
    follow_start();
#endif
    network=xEventGroupCreate();
    ESP_ERROR_CHECK(esp_netif_init());
    ESP_ERROR_CHECK(esp_event_loop_create_default());
    esp_netif_create_default_wifi_sta();
    wifi_init_config_t init=WIFI_INIT_CONFIG_DEFAULT();
    ESP_ERROR_CHECK(esp_wifi_init(&init));
    ESP_ERROR_CHECK(esp_wifi_set_storage(WIFI_STORAGE_RAM));
    ESP_ERROR_CHECK(esp_event_handler_register(WIFI_EVENT,ESP_EVENT_ANY_ID,wifi_event,NULL));
    ESP_ERROR_CHECK(esp_event_handler_register(IP_EVENT,IP_EVENT_STA_GOT_IP,wifi_event,NULL));
    wifi_config_t wifi={0};
    memcpy(wifi.sta.ssid,cfg.ssid,sizeof(wifi.sta.ssid));
    memcpy(wifi.sta.password,cfg.pass,sizeof(wifi.sta.password));
    ESP_ERROR_CHECK(esp_wifi_set_mode(WIFI_MODE_STA));
    ESP_ERROR_CHECK(esp_wifi_set_config(WIFI_IF_STA,&wifi));
    ESP_ERROR_CHECK(esp_wifi_start());
    // Retain the SuperMini RF setting verified with the original Paperbot firmware.
    const int8_t paperbot_tx_power_qdbm = 34;
    ESP_ERROR_CHECK(esp_wifi_set_max_tx_power(paperbot_tx_power_qdbm));
    ESP_ERROR_CHECK(esp_wifi_set_ps(WIFI_PS_NONE));
    ESP_ERROR_CHECK(esp_wifi_connect());
    for (;;) {
        xEventGroupWaitBits(network,1,pdFALSE,pdTRUE,portMAX_DELAY);
        int fd=socket(AF_INET,SOCK_STREAM,0);
        if (fd>=0) {
            struct sockaddr_in addr={.sin_family=AF_INET,.sin_port=htons(PORT),
                                     .sin_addr.s_addr=inet_addr(cfg.host)};
            struct timeval rx_timeout={.tv_sec=25}, tx_timeout={.tv_sec=1};
            int one=1;
            setsockopt(fd,IPPROTO_TCP,TCP_NODELAY,&one,sizeof(one));
            setsockopt(fd,SOL_SOCKET,SO_SNDTIMEO,&tx_timeout,sizeof(tx_timeout));
            setsockopt(fd,SOL_SOCKET,SO_RCVTIMEO,&rx_timeout,sizeof(rx_timeout));
            if (!connect(fd,(struct sockaddr *)&addr,sizeof(addr)) && authenticate(fd)) {
                char ready;
                if (transfer(fd,&ready,1,false) && ready=='R') dialogue(fd);
            }
            close(fd);
        }
        vTaskDelay(pdMS_TO_TICKS(1500));
    }
}
