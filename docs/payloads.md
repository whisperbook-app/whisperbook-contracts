# Wire v1.0.0 payload agreement

Normative wire v1.0.0 agreement; the JSON schemas are the machine-readable structural source of truth. Each payload is a closed object. An artifact field is a complete ArtifactRef `{schema_id,schema_version,sha256,media_type,byte_length}`. References inside inputs and every transitive dependency must occur in `request.input_artifacts`. Portable messages never contain local paths. Every JSON artifact contains `schema_id` and `schema_version:1`; schema IDs below have the prefix `whisperbook.`.

| operation_id (operation_version 1) | Required payload fields | Optional fields | Primary output schema_id |
|---|---|---|---|
| document.capture | exactly one of content_utf8:string or content_artifact:ref; media_type:string, source_name:string, language:string | — | source_snapshot |
| document.extract | source_snapshot:ref | — | raw_book |
| document.prepare | raw_book:ref, language:string | — | reading_book |
| document.reconcile | reading_book:ref, corrections:ref | previous_reading_book:ref | reconciliation |
| cast.segment | reading_book:ref, chapter_id:string | context:ref[], constraints:ref | segmentation |
| cast.mentions | reading_book:ref, segmentation:ref | context:ref[], constraints:ref | mentions |
| cast.reconcile | mention_sets:ref[] | accepted_cast:ref, corrections:ref, context:ref[], scope:{chapter_ids:string[]} | cast_candidates |
| cast.attribute | reading_book:ref, segmentation:ref, cast_candidates:ref | prior_attribution:ref, accepted_cast:ref, context:ref[], constraints:ref | attribution |
| cast.describe | cast_candidates:ref, candidate_id:string | accepted_cast:ref, context:ref[], constraints:ref | character_sheet |
| voice.suggest | cast_candidates:ref, voice_library:ref | — | voice_assignment |
| conductor.plan | reading_book:ref, segmentation:ref, attribution:ref, voice_assignment:ref | accepted_cast:ref, pronunciations:ref, context:ref[], constraints:ref | script |
| voice.prepare | script:ref, utterance_id:string | — | render_request, realized_text_map |
| voice.synthesize | render_request:ref | — | take (references exact audio bytes) |
| voice.timing | take:ref, render_request:ref | — | timing |
| voice.export | script:ref, takes:ref[], timings:ref[], format:string | — | export_manifest |

All artifact shapes are in `schemas/artifacts/`. Empty arrays are legal unless the schema says otherwise. Unknown semantics in required_features must fail unsupported. Profiles identify exact adapter version, model asset references and JSON settings; implementations validate their own settings, rather than ignore unknown settings silently.

## Core artifact field agreement

- `source_snapshot`: `source_name,media_type,language,content` (ref to exact captured bytes). Capture accepts inline UTF-8 or an explicit content_artifact reference to exact bytes. Binary format parsing must be honestly advertised by the adapter. URL fetching is unsupported until a separately authorized acquisition adapter exists.
- `raw_book`: `source_snapshot,source_text` refs, `blocks:[{block_id,text,source_range:{start,end},source_id?,role?}]`, `language,coverage`, optional `source_units:[{source_id,range,page?,path?}]`. source_text is the normalized extracted UTF-8 byte artifact; ranges index those bytes. For text/plain it may be the same exact content bytes. Binary original remains source_snapshot.content; EPUB/PDF locators belong to source_units.
- `reading_book`: `raw_book` ref, `language,chapters:[{chapter_id,title,block_ids}],blocks:[{block_id,text,role,source_ranges:[{start,end}]}],source_map:[{block_id,reading_range,raw_block_id,raw_range}],coverage`. source_map is REQUIRED and maps UTF-8 ranges in reading blocks to UTF-8 ranges in retained raw blocks; multiple entries preserve split/join evidence. source_ranges index raw_book.source_text.  Roles: narration, dialogue, heading, note, furniture, unknown. Skip does not erase source. Optional host projection fields: projection_of:reading_book ref, correction_ids:string[], correction_map:[{correction_id,block_id,reading_range,original_reading_range,anchor}]; they account for explicit accepted replacement text while preserving unchanged source mappings.
- `corrections`: `corrections:[{correction_id,logical_target_id,kind,value,anchor,made_at}]`. Anchor: `{source_snapshot:ref,range:{start,end},quote,prefix,suffix}`. Kind speaker/role/text/inclusion/voice/regenerate; value string; host owns logical IDs.
- `reconciliation`: `reading_book,corrections` refs, `placements:[{correction_id,status,block_id?,range?,segments?:[{block_id,range}],candidates?:[{block_id,range}]}]`; status attached/unplaced/ambiguous. attached requires block_id+range or nonempty segments; other statuses do not claim applied ranges. No destructive implicit correction application.
- `segmentation`: `reading_book` ref, `chapter_id,spans:[{span_id,block_id,range:{start,end},kind}]`; kind narration/dialogue. Ranges index that reading block's UTF-8 text.
- `mentions`: `reading_book,segmentation` refs, `chapter_id,mentions:[{mention_id,block_id,range,text,kind}]`; kind name/pronoun/description.
- `cast_candidates`: `mention_sets` refs, `base_cast:ref|null`, `candidates:[{candidate_id,labels:[string],evidence:[{mentions:ref,mention_id}]}]`. Candidate IDs are derived suggestions, never accepted character IDs.
- `attribution`: `reading_book,segmentation,cast_candidates` refs, `decisions:[{span_id,speaker_kind,candidate_id?,confidence:number|null,alternatives:[{candidate_id,confidence:number|null}],evidence:[{block_id,range}]}]`; speaker_kind candidate/narrator/unknown. Only candidate uses candidate_id. Unknown confidence is null rather than a fabricated probability. Evidence spans are mandatory, although an unresolved decision may have an empty list.
- `character_sheet`: `cast_candidates` ref, `candidate_id,description,evidence:[string]`. Evidence entries are mention IDs present in candidate evidence; prose is a suggestion.
- `voice_library`: `voices:[{voice_id,engine_id,preset_id,language,license,model_assets:[ref]}]`. A library is an explicit immutable input; no installed voice discovery changes semantic output.
- `voice_assignment`: `cast_candidates,voice_library` refs, `assignments:[{speaker_kind,candidate_id?,voice_id}],narrator_voice_id`. Assignment is a proposal until conductor acceptance.
- `script`: `reading_book,segmentation,attribution,voice_assignment` refs, `chapter_id,utterances:[{utterance_id,block_id,range,text,speaker_kind,candidate_id?,voice_id,pause_after_ms}]`. Semantic text; engine normalization belongs in Voice. IDs are script-local; host accepted utterance identity is distinct.
- `realized_text_map`: `script` ref, `utterance_id,engine_text,segments:[{reading_range:{start,end},engine_range:{start,end}}],realization_version`. reading_range indexes the reading block named by the Script utterance.block_id; engine_range indexes engine_text. Relates intended submitted text, not observed spoken words.
- `render_request`: `script,realized_text_map` refs, `utterance_id,engine_text,voice_id,engine_id,preset_id,language,model_assets:[ref],settings:{},variant_id`, optional `context:[{text,position:before|after,language}]`. variant_id is requested regeneration identity; not execution/attempt/take identity.
- `take`: `render_request,audio` refs, `take_id,sample_rate,channels,sample_frames,encoding,variant_id`. Encoding pcm_s16le/wav; diagnostic tones MUST be declared diagnostic in capabilities/provenance and cannot claim speech quality.
- `timing`: `take,audio,render_request` refs, `sample_rate,method,confidence,granularity,intervals:[{text_range:{start,end},start_frame,end_frame}]`. text_range indexes render_request.engine_text. granularity sentence/word; exact take/audio digest and decoded sample frame timeline binding required.
- `export_manifest`: `script` ref, `takes,timings` ref arrays, `format,audio` ref. Export cannot silently choose different takes.

## Execution protocol

Invocation/event/result field names are fixed by the integration handshake. The `schemas/` documents specify typed events, provenance, limits, capabilities, conductor commands and companion controls. Completion requires verified available artifacts; host adoption is separate and revision checked. Host artifact access is the set of full reference tuples in explicit grants, not all objects in a store.

All payload and artifact schemas and compact examples are published in this repository. The [protocol](protocol.md) defines semantic checks that JSON Schema cannot express, including UTF-8 boundaries, interval ordering, referenced text/media bounds, exact profiles and full transitive grants. Unknown optional top-level artifact metadata is tolerated for minor compatibility; operation payloads and nested structures are closed.

[Immutable model profiles](model-profiles.md) explains how existing references
and adapter-owned settings carry neural models without a shared model loader.
Explicit Voice profile settings must match prepared render settings, with
variant_id bound to the render's top-level field; reserved identity helpers
are render-only.

## Additional immutable host artifacts

- `cast_snapshot`: `revision_id,characters:[{logical_character_id,labels:[string],anchors:[Anchor],voice_id?:string}],bindings:[{candidate_id,logical_character_id,cast_candidates:ref}],redirects:[{from_logical_character_id,to_logical_character_id}]`. The conductor owns these accepted logical IDs; the explicit base snapshot prevents hidden host state inside Cast.
- `pronunciation_intents`: `entries:[{intent_id,written,spoken,language,anchor?:Anchor}]`. Pronunciations enter Conductor explicitly and are realized by Voice.
- `book_revision`: `revision_id,source_snapshots:ref[],reading_slices:ref[],reconciliation_maps:ref[],coverage`. Ordered slice manifests distinguish missing material from completed coverage.
- `export_snapshot`: `snapshot_id,requirements_revision,script:ref,takes:ref[],timings:ref[],format`. It freezes export selection; no worker reselects takes.

## Identity and host commands

The generic derivation projection is in `derivation-identity.schema.json`. Synthesis has the narrower **effective content** projection in `synthesis-identity.schema.json`: engine_text, language, exact engine/preset/model assets, exact execution_profile, output settings, bounded context, variant_id and sorted unique required_features. Script/whole-book hashes, realized-map provenance, script-local utterance IDs, and display voice aliases do not affect synthesis identity. Reserved render.settings helpers profile_hash/effective_key are omitted from output_settings to avoid self-reference; every actual output-affecting setting remains included. `conformance/derivation-keys.json` proves unrelated chapter, display rename and map provenance changes retain a key, while text, voice and regeneration changes invalidate it. Logical utterance identity belongs to the conductor and survives unrelated Script updates.

Conductor commands use `{command_id,book_id,expected_revision,type,payload}`; exact typed payloads are in `conductor-command.schema.json`. Execution controls use the discriminated union in `execution-command.schema.json`; HTTP wrappers belong to companion and keep the portable invocation unchanged. Accepted voice assignments and source/correction state are explicit inputs to planning. An execution completion is not book adoption.

The complete versioned application boundary is documented in [Conductor API](conductor-api.md): observations, snapshots, receipts, typed book events, work intentions and local C/JSON calls. `conductor-view` is a deprecated alias for the actual public snapshot.
