// Included in the research copy of simcore-match/session.rs only.
impl Session {
    pub fn scenario(&self, seed: u32, seen: &[String]) -> Result<Self,String> {
        use crate::pool::{banned_chess_for_bonds, draw_disabled_bonds, SharedPool, SharedItemPool};
        use crate::waves::{setup_match_waves,build_normal_wave};
        let mut fork = self.clone_for_trial(Some(seed));
        let m = &mut fork.flow.game;
        let r = m.state.round;
        let difficulty = m.state.mode_id.strip_prefix("mode_single_")
            .and_then(|s| s.parse::<u8>().ok());
        if !matches!(difficulty, Some(1..=20)) || !(1..=14).contains(&r) || !m.state.is_prep() {
            return Err("solo 1-20 preparation required".into());
        }
        // Use a marginal over unobserved enemy schedules. No original picks or future IDs.
        let mut setup = setup_match_waves(&m.gd,&mut m.rng.setup);
        setup["stageId"] = json!(m.state.stage_id);
        if r == 14 {
            setup["bossId"] = json!(m.state.boss_id);
        }
        m.state.battle_prefix = format!("trial{seed}");
        m.state.boss_id = setup["bossId"].as_str().map(str::to_owned);
        m.state.hidden_boss_id = setup["hiddenBossId"].as_str().map(str::to_owned);
        m.state.factions = serde_json::from_value(setup["factions"].clone()).map_err(|e|e.to_string())?;
        m.wave_setup = setup;
        m.state.boss_pairs_round = None;
        m.state.boss_pairs = Value::Null;
        if r == 14 {
            m.plan_boss_waves();
        } else {
            m.state.wave = json!(build_normal_wave(&m.gd,&mut m.rng.waves,&m.wave_setup,r)).into();
        }
        // Empty seen means an end-of-prep tactical trial. No shop lookup in that path.
        if !seen.is_empty() {
            let choice = m.state.bond_choice.as_ref().ok_or("missing choice")?;
            let off = &choice.groups[1-choice.picked.ok_or("not picked")?];
            let mut valid = false;
            for _ in 0..2048 {
                let mut bans = draw_disabled_bonds(&m.gd,&mut m.rng.setup);
                bans.drawn.extend(off.iter().cloned());
                bans.drawn.sort();
                let banned = banned_chess_for_bonds(&m.gd,&bans.drawn,&bans.static_off);
                if seen.iter().any(|k| banned.contains(k)) { continue; }
                m.state.disabled_bonds = bans.drawn;
                m.state.banned_chess = banned;
                valid = true;
                break;
            }
            if !valid {return Err("no compatible pool".into());}
            m.pool = SharedPool::new(m.gd.clone(),&m.state.banned_chess);
            m.item_pool = SharedItemPool::new(m.gd.clone());
            let p = &m.players[0];
            for u in p.board.iter().map(|(_,p)|p).chain(p.hand.iter().flatten()).chain(p.temp.iter().flatten()) {
                let base = m.gd.base_id_of(&u.id);
                let count = if m.gd.is_golden(&u.id) {m.gd.golden_copies()} else {1};
                m.pool.take(&base,count,false);
            }
        }
        Ok(fork)
    }

    pub fn probes(&self,seeds:&[u32],actions:&[Value]) -> Result<Value,String> {
        let mut rows = Vec::new();
        for &seed in seeds {
            let base = self.scenario(seed,&[])?;
            let mut scores = Vec::new();
            for action in actions {
                let mut f = base.clone_for_trial(None);
                if action[0]=="move" || action[0]=="equip" {
                    f.step(f.decision().ok_or("no prep")?.id,action)?;
                } else if action[0]!="end" {return Err("unsupported tactical action".into());}
                f.step(f.decision().ok_or("missing end")?.id,&json!(["end"]))?;
                let m = &f.flow.game;
                if m.state.sim_errors != 0 {return Err("trial failed".into());}
                let p = &m.players[0];
                scores.push(json!([p.lp,p.stats["leaks"],p.stats["bossDamage"],p.stats["kills"],
                    m.state.hidden_reached || f.result().is_some_and(|v|v["victory"]==true)]));
            }
            rows.push(scores);
        }
        Ok(json!({"scores":rows}))
    }
}
