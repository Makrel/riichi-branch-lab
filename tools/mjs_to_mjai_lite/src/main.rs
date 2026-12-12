mod convert;
mod events;
mod proto;
mod tiles;

use anyhow::{Context, Result};
use std::fs;
use std::path::PathBuf;

fn main() -> Result<()> {
    let mut args = std::env::args().skip(1);
    let input = PathBuf::from(args.next().context("usage: mjs-to-mjai-lite <input.pb> <output.mjai.json>")?);
    let output = PathBuf::from(args.next().context("usage: mjs-to-mjai-lite <input.pb> <output.mjai.json>")?);
    let raw = fs::read(&input).with_context(|| format!("read {}", input.display()))?;
    let record = proto::decode_game_record(&raw).with_context(|| format!("decode {}", input.display()))?;
    let (events, unknown) = convert::collect_events(&record.records)?;
    if unknown > 0 {
        eprintln!("skipped {} unknown actions", unknown);
    }
    let mjai = convert::events_to_mjai(&record.player_names, &events)?;
    if let Some(parent) = output.parent() {
        fs::create_dir_all(parent)?;
    }
    let mut text = String::new();
    for event in mjai {
        text.push_str(&serde_json::to_string(&event)?);
        text.push('\n');
    }
    fs::write(&output, text)?;
    println!("{} records -> {} events -> {}", record.records.len(), events.len(), output.display());
    Ok(())
}
