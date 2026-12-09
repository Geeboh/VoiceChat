# Scene audio starter presets

**Specification only. No preset in this document is connected to an executor or
claimed to work in the current application.** The machine-readable companion is
[`config/scene-audio-presets.json`](../config/scene-audio-presets.json). Every entry
has `status: contract_only`; the catalog also declares `specification_only: true`
and `execution_connected: false`.

This is a curated starting library for an LLM and a human designer. It is not an
exhaustive list of emotions or a requirement to enumerate every imaginable sound.
Freeform voice direction and scene descriptions remain available through their
qualified adapters. A preset is a discoverable recipe idea that can be composed,
adapted, auditioned and saved as a new revision.

## Catalog composition

The catalog contains **128 entries: 28 environments, 28 atmospheres, 32 voice/effect
presets, and 40 specials**. The specials include **36 additional scene workflows**
plus four foundational listening modes: dry inner narration, binaural beats,
monaural beats and isochronic pulses.

- **Environment** describes the acoustic treatment of a source or space.
- **Atmosphere** is an independently mixed bed or collection of events.
- **Voice effect** changes a performance request or processing recipe.
- **Special** composes actors, movement, routing, events, interaction or export.

A blanket fort can therefore be combined with rain on the roof, a quiet companion
voice and a chaptered journey. Changing rain intensity must not replace the voice;
changing the voice must not reset the scene timeline.

## What the fields mean

Each entry has a stable ID, category, title, brief, semantic adjustable-control names,
logical required capabilities, logical effect modules, realization method, required
asset kinds and implementation status. Capability/module strings describe the work
an eventual adapter must perform; **they are not installed plugin names or shell
commands**. They must be resolved against live capability discovery before use.

Control names are intentionally descriptive. Before accepting values, the actual
adapter must return their types, units, bounds, defaults, smoothing behavior and
implementation layer. A `pace_request` is best-effort model direction. A qualified
`tempo_ratio` is an explicit time-processing operation. Neither implies that the
pinned Qwen HTTP `speed` field works. Native model controls, DSP controls, scene
controls and unsupported controls must remain distinguishable in tool results.

No asset ID, file path or external URL in this catalog is bound to live audio.
Recorded presets require a separately imported recording. A room response can use
a qualified measured impulse response or an explicitly labelled algorithmic
approximation. It must report which was chosen.

## Environments

These names describe intended listening character, not measured or physically
accurate reconstructions. Outdoor echoes and enclosed-room reverb require different
recipes. The direct voice and reverberant send must be independently controllable.

| ID | Preset and purpose | Adjustable controls |
| --- | --- | --- |
| `environment.blanket_fort` | **Blanket fort** — Close, heavily damped enclosure with soft boundaries and little reverberation. | `enclosure_scale`, `absorption`, `dry_wet`, `opening_fraction` |
| `environment.bedroom` | **Quiet bedroom** — Small furnished room with restrained reflections and close speech. | `room_scale`, `decay_seconds`, `pre_delay_ms`, `dry_wet` |
| `environment.living_room` | **Furnished living room** — A comfortable medium room with soft furniture and natural conversation distance. | `room_scale`, `absorption`, `source_distance_m`, `dry_wet` |
| `environment.small_office` | **Small office** — A modest working room with short reflections and controlled background space. | `room_scale`, `decay_seconds`, `early_reflection_level`, `dry_wet` |
| `environment.library` | **Library reading room** — Subdued public room with restrained tails; silence and room tone are separate layers. | `room_scale`, `absorption`, `early_reflection_level`, `dry_wet` |
| `environment.recording_booth` | **Recording booth** — Very dry recording presentation for intelligible auditions and reference comparisons. | `absorption`, `early_reflection_level`, `dry_wet` |
| `environment.bathroom` | **Tiled bathroom** — Small reflective room with bright early reflections. | `room_scale`, `decay_seconds`, `high_frequency_damping`, `dry_wet` |
| `environment.kitchen` | **Domestic kitchen** — Hard surfaces and short, irregular reflections around a conversational source. | `room_scale`, `early_reflection_level`, `high_frequency_damping`, `dry_wet` |
| `environment.stairwell` | **Concrete stairwell** — Vertical enclosed space with repeated reflections and a longer tail. | `height_scale`, `decay_seconds`, `reflection_spacing_ms`, `dry_wet` |
| `environment.hallway` | **Long hallway** — Narrow interior with directional echo suggestions and distant voices. | `length_scale`, `reflection_spacing_ms`, `source_distance_m`, `dry_wet` |
| `environment.classroom` | **Classroom** — Medium occupied room intended for several seated speakers. | `room_scale`, `occupancy_absorption`, `source_distance_m`, `dry_wet` |
| `environment.cafe_room` | **Cafe interior** — An intimate public interior; cafe activity is an independently mixed atmosphere. | `room_scale`, `decay_seconds`, `occupancy_absorption`, `dry_wet` |
| `environment.wooden_cabin` | **Wooden cabin** — Small timber interior with a warm, short response. | `room_scale`, `high_frequency_damping`, `early_reflection_level`, `dry_wet` |
| `environment.tent` | **Canvas tent** — Soft, close enclosure with weather heard beyond its boundary. | `enclosure_scale`, `opening_fraction`, `occlusion_amount`, `dry_wet` |
| `environment.car_cabin` | **Parked car cabin** — Compact damped interior with nearby surfaces; engine and road audio are optional. | `cabin_scale`, `window_open_fraction`, `occlusion_amount`, `dry_wet` |
| `environment.train_carriage` | **Train carriage** — Elongated carriage acoustics; motion and passengers remain separate layers. | `carriage_scale`, `decay_seconds`, `source_distance_m`, `dry_wet` |
| `environment.ship_cabin` | **Ship cabin** — Compact enclosed cabin with short reflections and adjustable damping. | `cabin_scale`, `decay_seconds`, `high_frequency_damping`, `dry_wet` |
| `environment.submarine_compartment` | **Submarine compartment** — A confined metallic enclosure; machinery is an optional independent bed. | `enclosure_scale`, `resonance_amount`, `decay_seconds`, `dry_wet` |
| `environment.cave` | **Stone cave** — Uneven reflective chamber with adjustable long-tail character. | `chamber_scale`, `decay_seconds`, `pre_delay_ms`, `dry_wet` |
| `environment.cathedral` | **Cathedral** — Large reverberant space with speech clarity preserved through the direct path. | `hall_scale`, `decay_seconds`, `pre_delay_ms`, `dry_wet` |
| `environment.theatre` | **Theatre auditorium** — Stage-to-seat perspective with an adjustable audience-absorption approximation. | `hall_scale`, `occupancy_absorption`, `source_distance_m`, `dry_wet` |
| `environment.concert_hall` | **Concert hall** — Broad hall response with separately adjustable direct sound and late tail. | `hall_scale`, `decay_seconds`, `early_reflection_level`, `dry_wet` |
| `environment.warehouse` | **Empty warehouse** — Large sparse interior with hard reflections and a long decay. | `room_scale`, `decay_seconds`, `reflection_spacing_ms`, `dry_wet` |
| `environment.courtyard` | **Open courtyard** — Open overhead space with a few surrounding-wall reflections. | `courtyard_scale`, `reflection_spacing_ms`, `early_reflection_level`, `dry_wet` |
| `environment.forest_clearing` | **Forest clearing** — Open-air direct sound with a subtle diffuse response; wildlife is a separate bed. | `source_distance_m`, `high_frequency_damping`, `early_reflection_level`, `dry_wet` |
| `environment.mountain_valley` | **Mountain valley** — Sparse long-distance echo suggestions rather than a dense indoor reverb tail. | `echo_delay_ms`, `echo_feedback`, `source_distance_m`, `dry_wet` |
| `environment.beach_shelter` | **Beach shelter** — A small covered space facing an open shore with adjustable exposure. | `opening_fraction`, `occlusion_amount`, `early_reflection_level`, `dry_wet` |
| `environment.outside_club` | **Outside a club** — Exterior listener perspective with interior music and speech muffled through a wall or doorway. | `door_open_fraction`, `occlusion_amount`, `lowpass_hz`, `interior_send_level` |

## Atmospheres

Atmosphere stems remain separate from room acoustics and speech. Imported recordings
need appropriate loop points or crossfades; procedural textures need deterministic
seeds and bounds. A procedural approximation must not be advertised as a field
recording. Event-level limits and speech ducking are part of the recipe.

| ID | Preset and purpose | Adjustable controls |
| --- | --- | --- |
| `atmosphere.gentle_rain` | **Gentle rain** — Soft continuous rain with a restrained texture. | `level_db`, `density`, `brightness`, `loop_crossfade_ms` |
| `atmosphere.heavy_rain` | **Heavy rain** — Dense rainfall with adjustable intensity and spectral balance. | `level_db`, `density`, `brightness`, `variation_amount` |
| `atmosphere.rain_on_roof` | **Rain on a metal roof** — Rain striking a resonant roof above the listener. | `level_db`, `density`, `resonance_amount`, `roof_send_level` |
| `atmosphere.rain_on_window` | **Rain on a window** — Close droplets and a muffled outdoor bed beyond glass. | `level_db`, `droplet_density`, `exterior_level_db`, `occlusion_amount` |
| `atmosphere.distant_thunder` | **Distant thunder** — Occasional low distant rumbles with a controllable event interval. | `level_db`, `event_interval_s`, `distance_m`, `transient_ceiling_db` |
| `atmosphere.storm_front` | **Storm front** — Rain, wind and thunder that develop gradually over a scheduled period. | `intensity`, `progression_seconds`, `event_interval_s`, `transient_ceiling_db` |
| `atmosphere.light_breeze` | **Light breeze** — A subtle broad noise texture with slow gust variation. | `level_db`, `gust_depth`, `gust_period_s`, `brightness` |
| `atmosphere.wind_in_trees` | **Wind in trees** — Leaf movement with an independent low wind bed. | `level_db`, `gust_depth`, `leaf_texture_level`, `stereo_width` |
| `atmosphere.gale_outside` | **Gale outside shelter** — Strong exterior wind, moderated by the chosen shelter boundary. | `level_db`, `gust_depth`, `occlusion_amount`, `opening_fraction` |
| `atmosphere.snow_wind` | **Snow and wind** — Sparse wind with soft granular snow movement as an artistic soundscape. | `level_db`, `gust_depth`, `granular_density`, `brightness` |
| `atmosphere.forest_day` | **Forest by day** — Birds, leaves and distant wildlife with bounded variation. | `level_db`, `bird_density`, `leaf_texture_level`, `event_interval_s` |
| `atmosphere.forest_night` | **Forest at night** — Insects, sparse night calls and a quiet vegetation bed. | `level_db`, `insect_density`, `call_interval_s`, `stereo_width` |
| `atmosphere.jungle` | **Jungle canopy** — A layered humid-forest soundscape with distinct near and distant events. | `level_db`, `event_density`, `distance_spread_m`, `stereo_width` |
| `atmosphere.ocean_shore` | **Ocean shore** — Repeated surf with adjustable wave intensity and spacing. | `level_db`, `wave_period_s`, `wave_intensity`, `stereo_width` |
| `atmosphere.open_water` | **Open water** — Open-water wash and occasional movement near an imagined vessel. | `level_db`, `wave_period_s`, `near_water_level`, `variation_amount` |
| `atmosphere.river` | **Flowing river** — Broad flowing-water bed with adjustable apparent distance. | `level_db`, `flow_intensity`, `brightness`, `distance_m` |
| `atmosphere.creek` | **Small creek** — Light irregular water movement and close small splashes. | `level_db`, `flow_intensity`, `splash_density`, `stereo_width` |
| `atmosphere.waterfall` | **Waterfall** — Dense water noise with separately controllable directness and room/environment send. | `level_db`, `flow_intensity`, `distance_m`, `reverb_send_level` |
| `atmosphere.fireplace` | **Indoor fireplace** — Close wood fire with a soft bed and sparse crackles. | `level_db`, `crackle_density`, `low_body_level`, `transient_ceiling_db` |
| `atmosphere.campfire` | **Outdoor campfire** — Open-air fire with sparse sparks; surrounding nature is a separate layer. | `level_db`, `crackle_density`, `spark_density`, `stereo_width` |
| `atmosphere.crickets` | **Crickets** — An insect pattern with controlled density and modest variation. | `level_db`, `event_density`, `pattern_variation`, `stereo_width` |
| `atmosphere.birdsong` | **Birdsong** — Individually placed bird calls from licensed or user-supplied sources. | `level_db`, `call_interval_s`, `position_spread_m`, `variation_amount` |
| `atmosphere.city_day` | **City by day** — Distant traffic and intermittent urban movement with speech-priority ducking. | `level_db`, `traffic_density`, `event_interval_s`, `ducking_amount` |
| `atmosphere.city_night` | **City at night** — Sparse urban activity, distant traffic and occasional footsteps. | `level_db`, `event_interval_s`, `distance_spread_m`, `ducking_amount` |
| `atmosphere.cafe_activity` | **Cafe activity** — Low chatter, cups and movement under the conversation. | `level_db`, `chatter_density`, `foley_density`, `ducking_amount` |
| `atmosphere.train_motion` | **Train motion** — Rhythmic rail movement and a stable carriage-motion bed. | `level_db`, `rhythm_rate`, `rumble_level`, `variation_amount` |
| `atmosphere.spaceship_hum` | **Spaceship hum** — Procedural machinery tones and air movement for a fictional vessel. | `level_db`, `tonal_mix`, `modulation_depth`, `brightness` |
| `atmosphere.soft_room_tone` | **Soft room tone** — A low unobtrusive bed that prevents an unnaturally empty recording feel. | `level_db`, `brightness`, `variation_amount`, `stereo_width` |

## Voice and character effects

Always preserve the dry source and the original voice profile. Model-instruction
recipes are best effort and only apply to checkpoints that expose that channel.
The pinned Qwen Base cloning path does not acquire CustomVoice instructions merely
because a preset asks for them. Presentation transformations need their own qualified
adapter and auditions; they are not implemented by adding a `sex` or `age` field to
an unsupported API.

Younger-/older-sounding and masculine-/feminine-/androgynous-sounding requests are
requested vocal presentations. They do not infer the source person's biological age,
sex or gender. A new synthetic voice and a transformed clone are different outcomes;
the tool must say which it produced and how identity preservation was assessed.

| ID | Preset and purpose | Adjustable controls |
| --- | --- | --- |
| `voice_effect.robot_ringmod` | **Ring-modulated robot** — A mechanical vocal texture from bounded ring modulation with a retained intelligible dry path. | `carrier_hz`, `modulation_depth`, `dry_wet`, `output_gain_db` |
| `voice_effect.robot_vocoder` | **Vocoder robot** — Speech-shaped synthetic carrier for a recognizably robotic voice. | `carrier_timbre`, `band_count`, `articulation_amount`, `dry_wet` |
| `voice_effect.clean_ai` | **Clean synthetic AI** — Controlled diction and restrained synthetic texture, avoiding accidental glitches. | `delivery_instruction`, `texture_amount`, `dry_wet` |
| `voice_effect.glitch_ai` | **Glitching AI** — Short scheduled stutters and spectral interruptions with an adjustable intelligibility floor. | `glitch_density`, `repeat_count`, `grain_ms`, `dry_wet` |
| `voice_effect.harmonic_alien` | **Harmonic alien** — A voice with selected harmonic companions and restrained modulation. | `harmony_intervals`, `modulation_depth`, `layer_level_db`, `dry_wet` |
| `voice_effect.chittering_alien` | **Chittering alien** — A stylized vocal layer with brief granular/chitter textures alongside clear speech. | `grain_ms`, `event_density`, `texture_level_db`, `dry_wet` |
| `voice_effect.deep_monster` | **Deep monster** — A lower, resonant fictional character while preserving the original dry recording. | `pitch_semitones`, `resonance_amount`, `dry_wet`, `output_gain_db` |
| `voice_effect.layered_monster` | **Layered monster** — A main voice plus independently tuned growl and double layers. | `layer_intervals`, `layer_level_db`, `roughness`, `dry_wet` |
| `voice_effect.underwater` | **Underwater voice** — An artistic underwater impression using muffling and gentle modulation, not a physical underwater propagation model. | `lowpass_hz`, `modulation_depth`, `bubble_texture_level`, `dry_wet` |
| `voice_effect.outside_club` | **Voice outside a club** — Muffled speech as if transmitted through a club wall; club music belongs to a separate scene layer. | `lowpass_hz`, `occlusion_amount`, `door_open_fraction`, `output_gain_db` |
| `voice_effect.field_radio` | **Field radio** — Narrow-band speech with optional communication noise and push-to-talk cues. | `band_low_hz`, `band_high_hz`, `noise_level_db`, `distortion_amount` |
| `voice_effect.telephone` | **Telephone voice** — A restrained telephone-style band-limited voice for dialogue scenes. | `band_low_hz`, `band_high_hz`, `distortion_amount`, `dry_wet` |
| `voice_effect.vintage_recording` | **Vintage recording** — Band limitation, light saturation and controlled wow/flutter around a preserved original. | `bandwidth`, `wow_depth`, `flutter_depth`, `noise_level_db` |
| `voice_effect.megaphone` | **Megaphone** — Directional PA-like speech with midrange emphasis and bounded saturation. | `bandwidth`, `mid_emphasis_db`, `distortion_amount`, `cone_width_deg` |
| `voice_effect.helmet_intercom` | **Helmet intercom** — Close filtered voice with an optional breath/communications bed. | `bandwidth`, `breath_texture_level`, `noise_level_db`, `dry_wet` |
| `voice_effect.airy_whisper` | **Airy whisper** — Request a soft airy whisper from a qualified model; DSP alone does not create a natural whispered performance. | `delivery_instruction`, `intensity_request`, `pace_request` |
| `voice_effect.soft_spoken` | **Soft-spoken companion** — Request gentle articulation, measured pacing and low intensity while preserving words. | `delivery_instruction`, `pace_request`, `intensity_request` |
| `voice_effect.authoritative` | **Authoritative delivery** — Request confident clear phrasing and controlled emphasis without equating authority with loudness. | `delivery_instruction`, `pace_request`, `emphasis_request` |
| `voice_effect.laughing_delivery` | **Amused or laughing delivery** — Request amusement and optional laughter from an engine that supports the behavior; word fidelity remains an audition gate. | `delivery_instruction`, `laughter_amount_request`, `pace_request` |
| `voice_effect.sad_delivery` | **Sad or tearful delivery** — Request a subdued or tearful performance; exact emotional realization is not guaranteed. | `delivery_instruction`, `intensity_request`, `pace_request` |
| `voice_effect.younger_sounding` | **Younger-sounding variant** — Create a requested younger-sounding presentation without estimating or asserting the source speaker's biological age. | `presentation_description`, `transformation_strength`, `identity_preservation_goal` |
| `voice_effect.older_sounding` | **Older-sounding variant** — Create a requested older-sounding presentation with auditioned pacing and texture; retain the original voice. | `presentation_description`, `transformation_strength`, `identity_preservation_goal` |
| `voice_effect.feminine_presentation` | **Feminine-sounding variant** — Create a requested feminine vocal presentation; this is not a sex classifier or an identity-preservation guarantee. | `presentation_description`, `transformation_strength`, `identity_preservation_goal` |
| `voice_effect.masculine_presentation` | **Masculine-sounding variant** — Create a requested masculine vocal presentation using a qualified adapter and an auditionable derivative. | `presentation_description`, `transformation_strength`, `identity_preservation_goal` |
| `voice_effect.androgynous_presentation` | **Androgynous-sounding variant** — Create a requested androgynous presentation without inferring personal identity from the recording. | `presentation_description`, `transformation_strength`, `identity_preservation_goal` |
| `voice_effect.giant_character` | **Giant character** — A stylized large character using bounded lowering, resonance and requested pacing. | `pitch_semitones`, `resonance_amount`, `pace_request`, `dry_wet` |
| `voice_effect.tiny_character` | **Tiny character** — A stylized small character with optional pitch lift and bright articulation; not an age estimate. | `pitch_semitones`, `brightness`, `dry_wet`, `output_gain_db` |
| `voice_effect.spectral_ghost` | **Spectral ghost** — A clear voice surrounded by a controlled delayed and diffuse ghost layer. | `echo_delay_ms`, `layer_level_db`, `decay_seconds`, `dry_wet` |
| `voice_effect.resonant_metal` | **Resonant metal character** — Metallic ringing around speech using a bounded resonator bank. | `resonance_frequencies`, `resonance_decay_s`, `dry_wet`, `output_gain_db` |
| `voice_effect.crystal_voice` | **Crystal voice** — Sparse bright harmonic echoes around a retained intelligible voice. | `harmony_intervals`, `echo_delay_ms`, `brightness`, `dry_wet` |
| `voice_effect.chorus_double` | **Chorus double** — A small number of controlled doubles with bounded detune and delay. | `double_count`, `detune_cents`, `delay_ms`, `layer_level_db` |
| `voice_effect.musical_vocoder` | **Musical vocoder** — A voiced carrier follows a supplied musical contour while retaining optional dry consonants. | `carrier_notes`, `band_count`, `articulation_amount`, `dry_wet` |

## Special compositions and listening modes

The first 36 entries below add independent composition, interaction and production
ideas. The final four define distinct basic listening modes. Most are multi-operation
workflows, not individual DSP filters. Multi-character playback may use sequentially
prepared speech sources; it does not establish simultaneous model inference.

| ID | Preset and purpose | Adjustable controls |
| --- | --- | --- |
| `special.doorway_transition` | **Doorway transition** — Blend acoustics and muffling as a door opens and a character crosses its boundary. | `duration_s`, `door_open_fraction`, `occlusion_amount`, `transition_curve` |
| `special.walking_dialogue` | **Walking dialogue** — Move a speaking actor along a route with optional material-matched footsteps. | `path_id`, `walking_speed_m_s`, `footstep_level_db`, `voice_distance_m` |
| `special.following_companion` | **Following companion** — Keep a voice at a chosen offset from the listener as the scene moves. | `offset_x_m`, `offset_y_m`, `offset_z_m`, `follow_smoothing_ms` |
| `special.perspective_swap` | **Perspective swap** — Change the listening viewpoint while preserving actor identities and timeline state. | `listener_anchor_id`, `transition_ms`, `orientation_mode` |
| `special.roundtable` | **Roundtable conversation** — Place several characters around a shared space and schedule distinct turns. | `actor_positions`, `turn_gap_ms`, `overlap_policy`, `room_preset_id` |
| `special.call_response` | **Call and response** — Schedule an intelligible lead phrase and a positioned reply. | `response_delay_ms`, `lead_actor_id`, `response_actor_ids`, `reply_level_db` |
| `special.crowd_murmur` | **Bounded crowd murmur** — Create a low non-primary crowd layer from approved assets or generated clips. | `source_count`, `density`, `distance_spread_m`, `level_db` |
| `special.choral_reply` | **Choral reply** — Render a coordinated reply from several defined actors without conflating them into one identity. | `actor_ids`, `entry_spread_ms`, `harmony_intervals`, `level_db` |
| `special.radio_network` | **Radio network** — Separate radio channels, call signs and transmission cues within a conversation. | `channel_ids`, `bandwidth`, `noise_level_db`, `transmission_policy` |
| `special.signal_handoff` | **Signal handoff** — Blend a voice between communication channels with a visible transition recipe. | `source_channel`, `target_channel`, `handoff_ms`, `dropout_amount` |
| `special.pa_announcement` | **Public-address announcement** — Deliver a timed announcement through positioned loudspeaker sources. | `speaker_positions`, `announcement_level_db`, `echo_delay_ms`, `ducking_amount` |
| `special.spacesuit_scene` | **Spacesuit perspective** — Separate close intercom speech from exterior impacts and interior machinery. | `intercom_level_db`, `interior_level_db`, `exterior_level_db`, `occlusion_amount` |
| `special.memory_echo` | **Memory echo** — Replay a clearly identified earlier phrase as a scene effect without presenting it as a new factual statement. | `source_asset_id`, `delay_s`, `echo_level_db`, `repeat_count` |
| `special.dream_transition` | **Dream transition** — Gradually change acoustics, spectral texture and spatial scale between scene states. | `duration_s`, `target_scene_id`, `spectral_mix`, `spatial_scale` |
| `special.time_dilation` | **Time dilation** — Slow selected environmental layers while retaining intelligible foreground dialogue. | `target_bus_ids`, `tempo_ratio`, `transition_ms`, `voice_exclusion` |
| `special.approaching_storm` | **Approaching storm** — Schedule a seeded progression of rain, gusts and thunder distance. | `progression_s`, `start_intensity`, `end_intensity`, `transient_ceiling_db` |
| `special.shelter_transition` | **Move into shelter** — Contrast exposed weather with tent, cabin or vehicle acoustics over a smooth transition. | `shelter_preset_id`, `transition_ms`, `opening_fraction`, `exterior_level_db` |
| `special.dawn_cycle` | **Dawn soundscape cycle** — Move between night insects, dawn birds and daytime ambience using bounded event densities. | `cycle_duration_s`, `phase`, `event_density`, `variation_seed` |
| `special.foley_cues` | **Synchronized Foley** — Attach page turns, cups, fabric or other approved sounds to explicit scene cues. | `cue_ids`, `asset_ids`, `level_db`, `timing_offset_ms` |
| `special.object_resonance` | **Resonant objects** — Give selected object interactions a consistent material-inspired resonant response. | `material_profile_id`, `resonance_amount`, `decay_s`, `level_db` |
| `special.audio_scavenger_hunt` | **Audio scavenger hunt** — Present identifiable spatial clues with replay and hint controls. | `clue_ids`, `position_spread_m`, `hint_policy`, `replay_limit` |
| `special.audio_escape_room` | **Audio escape room** — Run a branching audio scenario with explicit object state, checkpoints and discoverable clues. | `scenario_id`, `difficulty_profile`, `checkpoint_id`, `hint_policy` |
| `special.language_cafe` | **Language-practice cafe** — Practice a conversation with distinct actors and adjustable room noise. | `language`, `actor_ids`, `noise_level_db`, `turn_gap_ms` |
| `special.interview_rehearsal` | **Interview rehearsal** — Rehearse a timed multi-person conversation with named roles and replayable turns. | `role_ids`, `turn_gap_ms`, `interruption_policy`, `feedback_mode` |
| `special.pronunciation_comparison` | **Pronunciation comparison** — Replay the user recording and a reference utterance with clear labels and matched playback controls. | `recording_asset_id`, `reference_asset_id`, `tempo_ratio`, `comparison_gap_ms` |
| `special.guided_exploration` | **Guided exploration** — Explore a branching soundscape with a consistent guide and explicit listener movement. | `scene_id`, `guide_persona_id`, `route_id`, `event_density` |
| `special.intelligibility_mix` | **Speech-priority mix** — Lower competing buses smoothly when a foreground voice speaks. | `ducking_db`, `attack_ms`, `release_ms`, `target_bus_ids` |
| `special.accessible_center` | **Accessible centered dialogue** — Keep dialogue centered and movement modest while retaining captions and optional ambience. | `dialogue_level_db`, `ambience_level_db`, `motion_limit`, `mono_mode` |
| `special.scene_bookmark` | **Scene bookmark** — Save a versioned scene state and resume with a short reacclimation fade. | `bookmark_name`, `resume_fade_ms`, `include_playhead`, `include_random_state` |
| `special.deterministic_replay` | **Deterministic replay** — Replay a stored schedule and random seed for repeatable comparison; live model determinism remains backend-specific. | `scene_revision`, `variation_seed`, `start_time_s`, `end_time_s` |
| `special.voice_ab_in_context` | **Voice A/B in context** — Compare two voices using the same text, room, scene and loudness policy. | `candidate_voice_ids`, `text_asset_id`, `scene_revision`, `comparison_gap_ms` |
| `special.dry_wet_comparison` | **Dry/wet comparison** — Compare the retained original speech with the complete processing recipe at matched subjective audition settings. | `source_asset_id`, `effect_recipe_id`, `comparison_gap_ms`, `level_match_mode` |
| `special.stem_export` | **Stem export** — Export dialogue, ambience, music, effects and a final mix with a versioned scene recipe. | `bus_ids`, `export_format`, `include_recipe`, `include_attribution` |
| `special.scene_macro` | **Inspectable scene macro** — Expand a named high-level action into bounded inspectable scene operations. | `macro_id`, `arguments`, `start_time_s`, `operation_budget` |
| `special.journey_chapters` | **Chaptered listening journey** — Sequence narration, ambience and transitions into a timed journey with pause, skip and resume. | `chapter_ids`, `duration_s`, `transition_ms`, `loop_policy` |
| `special.procedural_loop_variation` | **Non-repeating ambience loop** — Vary qualified loop layers within a saved seed and bounded parameter ranges. | `layer_ids`, `variation_seed`, `event_density`, `crossfade_ms` |
| `special.inner_narration` | **Dry inner narration** — A dry listener-relative centered presentation; subjective inside-the-head placement is not guaranteed. | `level_db`, `stereo_width`, `dry_wet`, `listener_relative` |
| `special.binaural_beat` | **Binaural beat texture** — Two different tones remain separated by ear; the frequency difference is an audio design parameter, not a promised brain state. | `carrier_hz`, `difference_hz`, `level_db`, `fade_ms` |
| `special.monaural_beat` | **Monaural beat texture** — Two tones are summed to create physical amplitude beating; this is distinct from ear-separated binaural beats. | `carrier_hz`, `difference_hz`, `level_db`, `fade_ms` |
| `special.isochronic_pulse` | **Isochronic pulse texture** — A smoothly amplitude-modulated carrier with explicit pulse rate and depth; no physiological state is asserted. | `carrier_hz`, `pulse_hz`, `modulation_depth`, `fade_ms` |

## Spatial rendering and perceptual limits

Use separate actor/source IDs and immutable voice revisions. Scene coordinates need
an explicit unit, handedness, forward axis and world-/listener-relative mode.
`PannerNode` provides position, orientation, distance/cone behavior and stereo HRTF
rendering, but it has no native Doppler control in the current API. A moving-source
pitch effect must be a separately qualified processing path. Built-in HRTF rendering
also does not expose a portable custom-HRTF selection parameter.

A dry centered voice can provide an inner-narration presentation. HRTF processing can
suggest external direction, but subjective inside/outside placement and exact
near-ear perception are not guaranteed. A centimetre-scale position with a generic
far-field HRTF is not evidence of a physically correct near-field renderer. Head
tracking, when available, needs its own pose source and timing qualification.

Convolution applies an impulse response; it does not by itself calculate walls,
geometry, moving obstructions or weather. A room impulse response and a rain loop are
different assets. An already-binaural recording must not automatically receive a
second HRTF pass. A stereo headphone renderer and a speaker/mono renderer need
separate output profiles.

Preserve direct and wet paths, crossfade room/graph changes, and account for tails.
Loop flags do not remove boundary clicks; decoded frame boundaries, crossfades,
seeding and playback-clock scheduling require implementation and tests. Immediate
user Stop must still silence the complete requested scope, including tails and loops.

## Binaural beats are not spatialization or a state guarantee

- **Binaural beat:** different carrier tones are kept separate for the two ears.
- **Monaural beat:** tones are summed so their interference produces amplitude beating.
- **Isochronic pulse:** a carrier is amplitude-modulated with an explicit pulse envelope.
- **HRTF rendering:** filters sound to suggest its spatial direction relative to a listener.

Ear-separated tone generators need a protected routing path so ordinary panning,
reverb, crossfeed or mono downmix cannot silently defeat their channel separation.
The catalog exposes frequency difference, pulse rate and level as audio parameters.
It makes no promise of alpha/theta entrainment, sleep, focus, hypnosis or therapeutic
results. Journey names describe an experience and user intention, not a measured
physiological condition. The cited systematic review reports inconsistent
brainwave-entrainment findings.

Use smooth start/stop envelopes, preserve the user's master level and output choice,
and expose immediate Stop. Digital level limits do not measure acoustic SPL at the
ear; the application must not infer a calibrated listening level from dBFS alone.

## Asset acquisition and provenance

No audio, room IR, HRTF, model weight or proprietary/private project material is
included here. The initial executable renderer should have a procedural baseline
and an import workflow, then add explicitly qualified assets.

| Candidate source | Useful material | Treatment |
| --- | --- | --- |
| [OpenAIR](https://www.york.ac.uk/physics-engineering-technology/research/communication-technologies/projects/open-acoustic-impulse-response-library/) | Measured room responses and metadata | Inspect each selected dataset. [Hoffmann Lime Kiln](https://www.openair.hosted.york.ac.uk/?page_id=518) explicitly identifies CC-BY-4.0 and attribution; that is not a blanket license grant for every catalog asset. |
| [Freesound](https://freesound.org/help/faq/) | Ambience, Foley and event recordings | Record the exact asset's license/creator. CC0, CC-BY, CC-BY-NC and legacy terms are distinct. Prefer clearly redistributable material for an optional distributable pack. |
| [EchoThief](https://www.echothief.com/) | Distinctive measured spaces | Qualify the exact package license before any redistribution. The current homepage directs commercial licensing inquiries to SDSU; do not label the collection generically unrestricted or Creative Commons. |
| [SOFA catalogs](https://www.sofacoustics.org/mediawiki/index.php/Files) | HRTF, BRIR and related spatial datasets | Inspect dataset licenses and conventions. A downloadable directory is not a blanket reuse license. |
| Procedural generators | Noise, oscillators, envelopes and simple textures | Record the generator version, seed and parameters; describe synthetic approximations honestly. |
| User imports | Personal recordings or separately obtained assets | Retain origin, permission/license information and checksums without sending private audio to a cloud service. |

The import record needs asset ID/hash, source, creator/provider, license text or ID,
attribution, redistribution status, sample rate, channels, duration, role and import
time. Spatial assets additionally need channel order, coordinate convention,
measurement/design method, source/listener geometry when known, normalization policy
and compatible renderer IDs. Unknown permissions remain unknown; they are not
silently converted into public-domain status.

Validate size, decoded duration, channel count, sample rate and file signatures;
reject paths/URLs supplied as executable instructions. Package exports carry the
applicable attribution and redistribution decisions with the assets. Preserve
lossless originals and dry speech; compact listening copies and final mixes can be
Opus, while reusable IR/HRTF data needs lossless storage.

## Qualification and implementation order

1. Build a small scene graph with separate dialogue/ambience/effect buses, bounded
   automation, level ramps, Stop and a deterministic procedural source.
2. Add loop/crossfade and stock filtering/delay, then a qualified room-response path.
3. Add stereo headphone positioning and separate speaker/mono presentation.
4. Add licensed/imported assets, explicit routing, scene serialization and dry/wet audition.
5. Add multi-actor scheduling, moving sources and narrative/event recipes.
6. Add computationally heavier worklet/native effects or voice conversion only behind
   their measured capability, cancellation and listening gates.

Every preset promotion records implementation, fixture verification, real-renderer
verification and human audition separately. No unavailable hardware should prevent
independent contract/implementation work, and no fixture should certify perceptual
quality. **All builds and testing take place inside the dedicated test VM.** The
removed CT581 is historical preflight evidence only. A future native renderer can
implement the same scene contract after its own qualification; this catalog does not
claim that such a renderer already exists.

## Primary technical references

- [W3C Web Audio](https://www.w3.org/TR/webaudio/): processing, scheduling, panning and convolution primitives.
- [MDN PannerNode](https://developer.mozilla.org/en-US/docs/Web/API/PannerNode): positional/directional control and stereo output.
- [MDN ConvolverNode](https://developer.mozilla.org/en-US/docs/Web/API/ConvolverNode): impulse-response convolution and normalization.
- [MDN AudioBufferSourceNode](https://developer.mozilla.org/en-US/docs/Web/API/AudioBufferSourceNode/AudioBufferSourceNode): playback, loop boundaries, rate and detune.
- [FFmpeg rubberband](https://ffmpeg.org/ffmpeg-filters.html#rubberband): optional tempo/pitch processing and shifted/preserved formants; it does not expose an arbitrary independent formant shift amount.
- [Pinned official Qwen README](https://github.com/QwenLM/Qwen3-TTS/blob/022e286b98fbec7e1e916cb940cdf532cd9f488e/README.md): checkpoint capability distinctions and design-to-clone workflow.
- [Pinned qwentts mode checks](https://github.com/ServeurpersoCom/qwentts.cpp/blob/2edb35f87b709a070b2d5379f77e5c52a1daa585/src/qwen.cpp): Base instruction restriction and reference/model mode validation.
- [Binaural beat entrainment review](https://journals.plos.org/plosone/article?id=10.1371/journal.pone.0286023): inconsistent results and limits of state-control claims.
