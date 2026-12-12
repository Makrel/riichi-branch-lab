# mjs-to-mjai-lite

Minimal converter from a synthetic `ResGameRecord` `.pb` (a Mahjong Soul
`GameDetailRecords` wrapper plus a `GameRecordHeader`) to MJAI JSON.

The decoder is adapted from
[`NikkeTryHard/tenhou-to-mjai`](https://github.com/NikkeTryHard/tenhou-to-mjai)
(Apache-2.0). It keeps only the protobuf/event conversion needed by the amae
pilot pipeline and adds two fixes for the records here:

- MJS stores the dealer's first draw inside the 14-tile `RecordNewRound` hand;
  it is emitted as the first `tsumo`.
- `RecordNoTile` carries packed `old_scores`/`delta_scores` arrays (and may
  carry none for an all-noten draw); all four deltas are emitted.
- `RecordChiPengGang.froms` is per tile; the called tile's source is the last
  entry.
- `RecordAnGangAddGang.type` is 3 = ankan and 2 = kakan.

The emitted `start_game` sets `aka_flag: false`: the project's pyriichi
replay compares tiles by rank and cannot remove the correct red-five instance
during calls. Tile ranks and all other fields remain intact; this is a pilot
limitation documented in `docs/15-amae-pilot.md`.

Build with a Rust toolchain (1.98+), then pass a `.pb` and an output path:

```bash
cargo build --release
target/release/mjs-to-mjai-lite input.pb output.mjai.json
```

Use `tools/amae_recorddata_convert.py` to synthesize the `.pb` from the
amae `recordData` + metadata JSON and to finish the `.mjlog` conversion.
