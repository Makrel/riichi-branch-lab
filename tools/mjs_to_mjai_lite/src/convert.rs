//! Minimal MJS GameDetailRecords -> MJAI conversion.

use anyhow::Result;
use serde_json::{json, Value};

use crate::events::{parse_record_action, AnGangAddGangType, ChiPengGangType, GameEvent};
use crate::proto::RecordAction;

pub fn events_to_mjai(
        player_names: &[String],
        events: &[GameEvent],
    ) -> Result<Vec<Value>> {
        let mut mjai_events = Vec::new();
        let num_players = player_names.len();

        // Start game event
        mjai_events.push(json!({
            "type": "start_game",
            "names": player_names,
            // The project's pyriichi replay compares tiles by rank and cannot
            // remove the correct red-five instance during calls. Red identity
            // is disabled for the pilot; tile ranks and all other data remain.
            "aka_flag": false,
        }));

        // Track state for reach_accepted (only on reacher's next DealTile).
        let mut pending_reach: Option<u32> = None;
        let mut dropped_reach = 0usize;
        // Last discarder for ron; reset each kyoku. Kakan sets it (chankan).
        let mut last_discarder: Option<u32> = None;
        let mut oya: u32 = 0;

        for event in events {
            match event {
                GameEvent::NewRound(nr) => {
                    if pending_reach.take().is_some() {
                        dropped_reach += 1;
                    }
                    last_discarder = None;
                    oya = nr.ju;

                    // Bakaze: 0->E,1->S,2->W,3->N, else corrupt.
                    let bakaze = match nr.chang {
                        0 => "E",
                        1 => "S",
                        2 => "W",
                        3 => "N",
                        n => anyhow::bail!("Invalid bakaze: {n}"),
                    };

                    // Collect tehais (starting hands). MJS stores the dealer's
                    // first drawn tile inside the 14-tile starting hand; MJAI
                    // expects 13-tile hands plus a separate tsumo event.
                    let mut tehais: Vec<Vec<&str>> = nr
                        .tiles
                        .iter()
                        .take(num_players)
                        .map(|t| t.iter().map(std::string::String::as_str).collect())
                        .collect();
                    let first_draw = if tehais.get(oya as usize).is_some_and(|h| h.len() == 14) {
                        tehais[oya as usize].pop()
                    } else {
                        None
                    };

                    mjai_events.push(json!({
                        "type": "start_kyoku",
                        "bakaze": bakaze,
                        "dora_marker": nr.dora_marker,
                        "kyoku": nr.ju + 1,
                        "honba": nr.ben,
                        "kyotaku": nr.liqibang,
                        "oya": nr.ju,
                        "scores": nr.scores,
                        "tehais": tehais,
                    }));
                    if let Some(pai) = first_draw {
                        mjai_events.push(json!({
                            "type": "tsumo",
                            "actor": oya,
                            "pai": pai,
                        }));
                    }
                }

                GameEvent::DealTile(dt) => {
                    // reach_accepted only when the reacher draws next.
                    if pending_reach == Some(dt.seat) {
                        pending_reach = None;
                        mjai_events.push(json!({
                            "type": "reach_accepted",
                            "actor": dt.seat,
                        }));
                    }

                    mjai_events.push(json!({
                        "type": "tsumo",
                        "actor": dt.seat,
                        "pai": dt.tile,
                    }));
                }

                GameEvent::DiscardTile(dt) => {
                    // Track last discarder for ron target calculation
                    last_discarder = Some(dt.seat);

                    // Check for riichi declaration
                    if dt.is_liqi || dt.is_wliqi {
                        mjai_events.push(json!({
                            "type": "reach",
                            "actor": dt.seat,
                        }));
                        pending_reach = Some(dt.seat);
                    }

                    mjai_events.push(json!({
                        "type": "dahai",
                        "actor": dt.seat,
                        "pai": dt.tile,
                        "tsumogiri": dt.moqie,
                    }));
                }

                GameEvent::ChiPengGang(cpg) => {
                    // MJS lists froms per tile; the called tile is the last
                    // tile and its source is the last from, not the first.
                    let target = cpg
                        .froms
                        .last()
                        .copied()
                        .ok_or_else(|| anyhow::anyhow!("empty chi/pon tiles"))?;
                    let pai = cpg
                        .tiles
                        .last()
                        .ok_or_else(|| anyhow::anyhow!("empty chi/pon tiles"))?;

                    // saturating: empty tiles already bailed via first/last above, so 0-len here is unreachable; take(0) stays a safe no-op.
                    match cpg.call_type {
                        ChiPengGangType::Chi => {
                            mjai_events.push(json!({
                                "type": "chi",
                                "actor": cpg.seat,
                                "target": target,
                                "pai": pai,
                                "consumed": cpg.tiles.iter().take(cpg.tiles.len().saturating_sub(1)).collect::<Vec<_>>(),
                            }));
                        }
                        ChiPengGangType::Pon => {
                            mjai_events.push(json!({
                                "type": "pon",
                                "actor": cpg.seat,
                                "target": target,
                                "pai": pai,
                                "consumed": cpg.tiles.iter().take(cpg.tiles.len().saturating_sub(1)).collect::<Vec<_>>(),
                            }));
                        }
                        ChiPengGangType::Daiminkan => {
                            mjai_events.push(json!({
                                "type": "daiminkan",
                                "actor": cpg.seat,
                                "target": target,
                                "pai": pai,
                                "consumed": cpg.tiles.iter().take(cpg.tiles.len().saturating_sub(1)).collect::<Vec<_>>(),
                            }));
                        }
                    }
                }

                GameEvent::AnGangAddGang(ag) => {
                    match ag.gang_type {
                        AnGangAddGangType::Ankan => {
                            // Passthrough: record's real tile repeated; 0m/0p/0s
                            // already map to 5Xr via tile_str_to_mjai.
                            let consumed = vec![ag.tiles.clone(); 4];
                            mjai_events.push(json!({
                                "type": "ankan",
                                "actor": ag.seat,
                                "consumed": consumed,
                            }));
                        }
                        AnGangAddGangType::Kakan => {
                            // Chankan needs the kakan actor as discarder.
                            last_discarder = Some(ag.seat);
                            mjai_events.push(json!({
                                "type": "kakan",
                                "actor": ag.seat,
                                "pai": &ag.tiles,
                            }));
                        }
                    }
                }

                GameEvent::Hule(h) => {
                    if pending_reach.take().is_some() {
                        dropped_reach += 1;
                    }

                    // One hora per winner (double-ron shares the discarder); bail instead of defaulting target to seat 0.
                    for hule in &h.hules {
                        let target = if hule.zimo {
                            hule.seat
                        } else {
                            match last_discarder {
                                Some(d) => d,
                                None => anyhow::bail!("ron without preceding discard"),
                            }
                        };
                        // Majsoul splits tsumo income: dealer collects qin x 3, non-dealer collects qin + 2 x xian (oya is the dealer seat).
                        let points = if hule.zimo {
                            if hule.seat == oya {
                                hule.point_zimo_qin * 3
                            } else {
                                hule.point_zimo_qin + hule.point_zimo_xian * 2
                            }
                        } else {
                            hule.point_rong
                        };
                        mjai_events.push(json!({
                            "type": "hora",
                            "actor": hule.seat,
                            "target": target,
                            "pai": hule.hu_tile,
                            "fu": hule.fu,
                            "points": points,
                            "deltas": h.delta_scores,
                            "scores": h.scores,
                        }));
                    }

                    mjai_events.push(json!({
                        "type": "end_kyoku",
                    }));
                }

                // NoTile = exhaustive draw carrying tenpai settlement scores; LiuJu = abortive draw carrying reason only, no scores.
                GameEvent::NoTile(nt) => {
                    if pending_reach.take().is_some() {
                        dropped_reach += 1;
                    }
                    // All-noten exhaustive draws carry no score info; emit a
                    // bare ryukyoku and let the mjlog builder use zero deltas.
                    if nt.scores.is_empty() && nt.delta_scores.is_empty() {
                        mjai_events.push(json!({"type": "ryukyoku"}));
                    } else {
                        mjai_events.push(json!({
                            "type": "ryukyoku",
                            "scores": nt.scores,
                            "deltas": nt.delta_scores,
                        }));
                    }

                    mjai_events.push(json!({
                        "type": "end_kyoku",
                    }));
                }


                GameEvent::LiuJu(lj) => {
                    if pending_reach.take().is_some() {
                        dropped_reach += 1;
                    }
                    match lj.liuju_type {
                        1 => mjai_events.push(json!({"type": "ryukyoku", "reason": "yao9"})),
                        2 => mjai_events.push(json!({"type": "ryukyoku", "reason": "reach4"})),
                        3 => mjai_events.push(json!({"type": "ryukyoku", "reason": "kan4"})),
                        4 => mjai_events.push(json!({"type": "ryukyoku", "reason": "kaze4"})),
                        5 => mjai_events.push(json!({"type": "ryukyoku", "reason": "ron3"})),
                        _ => mjai_events.push(json!({"type": "ryukyoku"})),
                    }

                    mjai_events.push(json!({
                        "type": "end_kyoku",
                    }));
                }

                GameEvent::BaBei(bb) => {
                    // North tile (kita) in 3-player mahjong
                    mjai_events.push(json!({
                        "type": "nukidora",
                        "actor": bb.seat,
                        "pai": "N",
                    }));
                }
            }
        }

        if pending_reach.take().is_some() {
            dropped_reach += 1;
        }
        if dropped_reach > 0 {
            eprintln!("dropped {} pending reach declarations without acceptance", dropped_reach);
        }
        // End game event
        mjai_events.push(json!({
            "type": "end_game",
        }));

        Ok(mjai_events)
    }

/// Parse all record actions into game events, counting unknown skips.
pub fn collect_events(records: &[RecordAction]) -> Result<(Vec<GameEvent>, usize)> {
    let mut events = Vec::new();
    let mut unknown = 0usize;
    for action in records {
        match parse_record_action(&action.name, &action.data)? {
            Some(event) => events.push(event),
            None => unknown += 1,
        }
    }
    Ok((events, unknown))
}
