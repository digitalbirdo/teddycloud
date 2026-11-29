#pragma once

#include <stdbool.h>
#include <stdint.h>
#include "toniefile.h"

#include "toniebox_state_type.h"
#include "handler_sse.h"
#include "mqtt.h"
#include "cJSON.h"

void toniebox_state_init();
toniebox_state_t *get_toniebox_state();
toniebox_state_t *get_toniebox_state_id(uint8_t id);

void tbs_tag_placed(client_ctx_t *client_ctx, uint64_t uid, bool valid);
void tbs_tag_removed(client_ctx_t *client_ctx, uint64_t uid, bool valid);
void tbs_knock(client_ctx_t *client_ctx, bool forward);
void tbs_tilt(client_ctx_t *client_ctx, bool forward);
void tbs_playback(client_ctx_t *client_ctx, toniebox_state_playback_t playback);
void tbs_playback_stop(client_ctx_t *client_ctx);
void tbs_playback_file(client_ctx_t *client_ctx, char *filepath);
void tbs_playback_system_sound(client_ctx_t *client_ctx, toniebox_state_system_sound_lang_t language, toniebox_state_system_sound_t system_sound);

/* Box state for sidecars: every change bumps one global sequence number, published in the
   State MQTT event and in /api/boxState, so a client can order a snapshot against events. */
uint32_t tbs_state_seq(void);
uint32_t tbs_state_seq_unlocked(void); /* caller holds MUTEX_BOX_STATE */
void tbs_state_changed(client_ctx_t *client_ctx);
uint8_t tbs_overlay_id(toniebox_state_t *state);
cJSON *tbs_state_to_json(uint8_t overlay_id, toniebox_state_t *state, uint32_t seq);

bool tbs_cmd_stop(uint8_t overlay_id);
bool tbs_cmd_set_vol_limit_spk(uint8_t overlay_id, uint32_t level);
bool tbs_cmd_set_vol_limit_hdp(uint8_t overlay_id, uint32_t level);
bool tbs_cmd_set_led(uint8_t overlay_id, uint32_t mode);
bool tbs_cmd_set_slap_enabled(uint8_t overlay_id, bool enabled);
bool tbs_cmd_set_slap_dir(uint8_t overlay_id, bool back_left);