# Pack options and licences on capability profiles (1.2.0 proposal)

A client draws a part's settings screen from the chosen host's `describe()`
answer. The host is the local processor library or the same processor behind a
server; both advertise packs the same way, so their options cannot drift apart.
This proposal adds three optional, capability-only fields to a capability
`profile_entry`: `pack`, `option_values` and `licences`. Schema:
[pack-options.schema.json](../schemas/pack-options.schema.json). Vectors:
[pack-options.json](../conformance/pack-options.json).

Nothing here changes an execution_profile, a request, a derivation key or any
stored byte. A request still names one advertised entry by its complete
`(profile_id, adapter_id, adapter_version, model_assets, settings)` tuple, as
[capability-profiles.json](../conformance/capability-profiles.json) states. An
`execution_profile` that carries `pack`, `option_values` or `licences` is
invalid.

## A pack is data

A pack is what a listener installs or chooses as one thing: "English speakers",
"Supertonic 3 voices". It carries:

- `pack_id`: stable across hosts and adapter versions;
- `labels`: display text by language tag;
- `axes`: the choices inside the pack, each with an `axis_id`, labels and its
  declared `values`. A pack with one entry has no axes.

A pack never carries code, a screen name or a class name. The screen is built
into the client and chosen by the client; the pack only feeds it. Download size
is the sum of the selected entry's `model_assets` byte lengths, so no separate
size field exists.

## Choosing selects one advertised entry

Every entry of a pack carries `option_values`: its one value on each axis of
that pack. A full choice of values selects at most one entry of an operation,
and the client then sends that entry's tuple verbatim. For the English speaker
ranker, the axis `accelerator` has the values `npu`, `gpu` and `cpu`, which
select `en-speaker-ranker-v1-htp`, `en-speaker-ranker-v1-gpu` and
`en-speaker-ranker-v1`. A partial choice, an undeclared value or an unknown
pack selects nothing; the client never guesses a nearest entry.

Within one capabilities document:

- every entry naming a `pack_id` carries an identical `pack` object, compared as
  RFC 8785 bytes;
- an entry has `option_values` exactly when it has `pack`, with exactly the
  declared axes and a declared value on each;
- within one operation, entries of one pack have distinct `option_values`;
- axis ids are distinct; values within an axis and language tags in a label map
  are distinct ASCII case-insensitively;
- `licences` appears only with `pack`, and its `(name, applies_to)` pairs are
  distinct.

## Licences as this host serves them

`licences` lists what the entry runs under: the model, the runtime, a voice or
data. Each licence states `commercial_use` as `allowed`, `blocked` or
`unknown` (record 0002 asks every manifest for that flag; `unknown` is the
honest value until it is settled). It may carry `text`, an ArtifactRef to the
exact UTF-8 licence text with schema id `whisperbook.licence_text`, granted like
any other artifact.

`acceptance_required` is the host's statement, not the model's. The same entry
can need no acceptance on the listener's own phone and need it on a server that
serves other people: Supertonic 3's OpenRAIL-M asks a hosted service to bind its
users to the use restrictions (record 0020). A client shows that licence and
records the listener's acceptance before it sends a request to that host.

## Compatibility

The fields are optional and capability-only. A client that ignores them sees
the 1.1.0 behaviour. A host that does not advertise them gives a client nothing
to draw a pack screen from; the client then offers the plain profile list.
