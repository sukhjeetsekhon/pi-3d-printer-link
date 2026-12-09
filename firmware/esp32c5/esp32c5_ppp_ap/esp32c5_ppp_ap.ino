/*
 * esp32c5_ppp_ap.ino - 2.4GHz Wi-Fi SoftAP + PPPoS USB-Serial Bridge for XIAO ESP32-C5
 *
 * Allows a Raspberry Pi (running pppd over /dev/ttyACM0) to use the XIAO ESP32-C5
 * as a dedicated 2.4GHz Access Point for a Bambu Lab P1S without needing USB-OTG.
 *
 * Wi-Fi SSID, password, and channel are stored in NVS (Preferences) and can be
 * updated over USB-Serial without recompiling via:
 *   PILINK_CFG:<ssid>\t<password>\t<channel>\n
 */

#include <Preferences.h>
#include <WiFi.h>
#include "esp_log.h"
#include "esp_wifi.h"
#include "lwip/ip_addr.h"
#include "lwip/netif.h"
#include "netif/ppp/pppapi.h"
#include "netif/ppp/pppos.h"

static const char *DEFAULT_AP_SSID = "Bambu-Pi-Link";
static const char *DEFAULT_AP_PASS = "bambulab123";
static const uint8_t DEFAULT_AP_CHANNEL = 6; // 2.4GHz channel 6

static Preferences prefs;
static String ap_ssid;
static String ap_pass;
static uint8_t ap_channel = DEFAULT_AP_CHANNEL;

static ppp_pcb *ppp = nullptr;
static struct netif ppp_netif;
static volatile bool ppp_connected = false;
static volatile bool ppp_need_reconnect = false;

static u32_t ppp_output_cb(ppp_pcb *pcb, const void *data, u32_t len, void *ctx) {
  (void)pcb;
  (void)ctx;
  if (len == 0) {
    return 0;
  }
  const uint8_t *bytes = static_cast<const uint8_t *>(data);
  size_t sent = 0;
  while (sent < len) {
    size_t chunk = Serial.write(bytes + sent, len - sent);
    if (chunk == 0) {
      delay(1);
      continue;
    }
    sent += chunk;
  }
  return static_cast<u32_t>(sent);
}

static void ppp_status_cb(ppp_pcb *pcb, int err_code, void *ctx) {
  (void)pcb;
  (void)ctx;
  if (err_code == PPPERR_NONE) {
    ppp_connected = true;
    ppp_need_reconnect = false;
  } else {
    ppp_connected = false;
    if (err_code != PPPERR_USER) {
      ppp_need_reconnect = true;
    }
  }
}

static void handle_config_command(const String &line) {
  // Format: PILINK_CFG:<ssid>\t<password>\t<channel>
  String payload = line.substring(11);
  payload.trim();

  int tab1 = payload.indexOf('\t');
  int tab2 = (tab1 >= 0) ? payload.indexOf('\t', tab1 + 1) : -1;
  if (tab1 < 0) {
    Serial.println("PILINK_CFG_ERR:invalid_format");
    return;
  }

  String new_ssid = payload.substring(0, tab1);
  String new_pass = (tab2 >= 0) ? payload.substring(tab1 + 1, tab2) : payload.substring(tab1 + 1);
  uint8_t new_chan = DEFAULT_AP_CHANNEL;
  if (tab2 >= 0) {
    int parsed = payload.substring(tab2 + 1).toInt();
    if (parsed >= 1 && parsed <= 13) {
      new_chan = static_cast<uint8_t>(parsed);
    }
  }

  if (new_ssid.length() == 0 || new_ssid.length() > 32) {
    Serial.println("PILINK_CFG_ERR:invalid_ssid");
    return;
  }
  if (new_pass.length() < 8 || new_pass.length() > 63) {
    Serial.println("PILINK_CFG_ERR:password_min_8_chars");
    return;
  }

  prefs.begin("pilink", false);
  prefs.putString("ssid", new_ssid);
  prefs.putString("pass", new_pass);
  prefs.putUChar("chan", new_chan);
  prefs.end();

  Serial.println("PILINK_CFG_OK");
  Serial.flush();
  delay(250);
  ESP.restart();
}

void setup() {
  // Silence ESP-IDF logs on Serial so they never corrupt the PPP stream
  esp_log_level_set("*", ESP_LOG_NONE);

  Serial.begin(921600);
  Serial.setTimeout(100);
  Serial.setTxBufferSize(2048);
  Serial.setRxBufferSize(2048);

  // Load SoftAP credentials from NVS (or fall back to defaults)
  prefs.begin("pilink", true);
  ap_ssid = prefs.getString("ssid", DEFAULT_AP_SSID);
  ap_pass = prefs.getString("pass", DEFAULT_AP_PASS);
  ap_channel = prefs.getUChar("chan", DEFAULT_AP_CHANNEL);
  prefs.end();

  if (ap_channel < 1 || ap_channel > 13) {
    ap_channel = DEFAULT_AP_CHANNEL;
  }

  // Configure 2.4GHz SoftAP for Bambu P1S
  WiFi.mode(WIFI_AP);
  WiFi.softAPConfig(
    IPAddress(192, 168, 4, 1),
    IPAddress(192, 168, 4, 1),
    IPAddress(255, 255, 255, 0)
  );
  WiFi.softAP(ap_ssid.c_str(), ap_pass.c_str(), ap_channel, 0, 4);

  // Keep Wi-Fi responsive (disable power-save on AP)
  esp_wifi_set_ps(WIFI_PS_NONE);

  // Initialize PPPoS client over USB-Serial
  ppp = pppapi_pppos_create(&ppp_netif, ppp_output_cb, ppp_status_cb, nullptr);
  if (ppp != nullptr) {
    pppapi_set_default(ppp);
    ppp_set_auth(ppp, PPPAUTHTYPE_NONE, "", "");
    pppapi_connect(ppp, 0);
  }
}

void loop() {
  static uint8_t rx_buf[512];

  int avail = Serial.available();
  if (avail > 0) {
    int peeked = Serial.peek();
    // Normal PPP frames start with 0x7E ('~'); ASCII 'P' or '\n'/'\r' indicates a config command
    if (!ppp_connected && (peeked == 'P' || peeked == '\n' || peeked == '\r')) {
      String line = Serial.readStringUntil('\n');
      line.trim();
      if (line.startsWith("PILINK_CFG:")) {
        handle_config_command(line);
        return;
      }
      if (line.length() > 0 && ppp != nullptr) {
        pppos_input_tcpip(ppp, reinterpret_cast<const uint8_t *>(line.c_str()), line.length());
      }
      return;
    }

    int to_read = avail > static_cast<int>(sizeof(rx_buf)) ? static_cast<int>(sizeof(rx_buf)) : avail;
    int n = Serial.readBytes(rx_buf, to_read);
    if (n > 0 && ppp != nullptr) {
      pppos_input_tcpip(ppp, rx_buf, n);
    }
  } else {
    delay(1);
  }

  if (ppp_need_reconnect && ppp != nullptr) {
    ppp_need_reconnect = false;
    delay(500);
    pppapi_connect(ppp, 0);
  }
}
