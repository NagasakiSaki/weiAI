"""Build the optional research engine in an isolated copy of the pinned GPL checkout."""
from pathlib import Path
import os
import shutil
import subprocess
from simulator.runtime import CHECKOUT, COMMIT, RELEASE

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT/"runs"/("scenario-engine-"+RELEASE)


def main():
    if subprocess.check_output(["git","rev-parse","HEAD"],cwd=CHECKOUT,text=True).strip()!=COMMIT:
        raise ValueError("unexpected engine revision")
    for name in ("crates","src","examples","build"):
        shutil.copytree(CHECKOUT/name,BUILD/name,dirs_exist_ok=True)
    for name in ("Cargo.lock","Cargo.toml"):
        shutil.copyfile(CHECKOUT/name,BUILD/name)
    src = BUILD/"crates/match/src"
    main = src/"main.rs"
    code = main.read_text(encoding="utf-8")
    if any(code.count(s)!=1 for s in ("enum Request {","match request {")):
        raise ValueError("research patch anchors changed")
    code = code.replace("enum Request {", """enum Request {
    Scenario {session:u64, seed:u32, seen:Vec<String>},
    Probes {session:u64, seeds:Vec<u32>, actions:Vec<Value>},""")
    code = code.replace("match request {", """match request {
                Request::Scenario{session,seed,seen} => {
                    if seen.is_empty() { return Err("missing public history".into()); }
                    let fork = sessions.get(&session).ok_or("bad session")?.scenario(seed,&seen)?;
                    let id = next;
                    next += 1;
                    sessions.insert(id,fork);
                    (id,true)
                }
                Request::Probes{session,seeds,actions} =>
                    return sessions.get(&session).ok_or("bad session")?.probes(&seeds,&actions),""")
    main.write_text(code,encoding="utf-8")
    with (src/"session.rs").open("a",encoding="utf-8") as f:
        f.write("\n"+(ROOT/"simulator/scenario.rs").read_text(encoding="utf-8"))
    env = os.environ.copy()
    cargo = "cargo"
    if (ROOT/".toolchain/cargo/bin/cargo.exe").is_file():
        env.update(CARGO_HOME=str(ROOT/".toolchain/cargo"),RUSTUP_HOME=str(ROOT/".toolchain/rustup"))
        cargo = str(ROOT/".toolchain/cargo/bin/cargo.exe")
    subprocess.run([cargo,"build","--locked","--release","--bin","simcore","-j","4"],
                   cwd=BUILD,env=env,check=True)


if __name__=="__main__":
    main()
