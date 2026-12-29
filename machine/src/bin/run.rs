//! Run a binary on this machine from a terminal: run PROGRAM [ARGS], its input from stdin.
//! Files named with +NAME are put in the machine first; with -v it says how many instructions it took.
use machine::{system::File, Machine, State};
use std::io::{Read, Write};
use std::rc::Rc;

fn main() {
    let mut args: Vec<String> = std::env::args().skip(1).collect();
    let verbose = args.first().is_some_and(|a| a == "-v");
    if verbose { args.remove(0); }
    let elf = std::fs::read(&args[0]).expect("a program to run");
    let (files, rest): (Vec<_>, Vec<_>) = args.into_iter().partition(|a| a.starts_with('+'));
    let words: Vec<&[u8]> = rest.iter().map(|a| a.as_bytes()).collect();
    let env: Vec<Vec<u8>> = std::env::vars().filter(|(k, _)| k.starts_with("COB")).map(|(k, v)| format!("{k}={v}").into_bytes()).collect();
    let env: Vec<&[u8]> = env.iter().map(|e| &e[..]).collect();
    let mut m = Machine::new(&elf, &words, &env).unwrap_or_else(|e| { eprintln!("{e}"); std::process::exit(126) });
    for f in files {
        let data = std::fs::read(&f[1..]).expect("a file");
        m.sys.files.push(File { name: f[1..].as_bytes().into(), data: Rc::new(data) });
    }
    std::io::stdin().read_to_end(&mut m.term.input).unwrap();
    m.term.closed = true;
    let t = std::time::Instant::now();
    m.run(u64::MAX, 0);
    let s = t.elapsed().as_secs_f64();
    std::io::stdout().write_all(&m.term.out).unwrap();
    if verbose { eprintln!("{} instructions, {:.0} million a second, {} snapshots", m.steps, m.steps as f64 / s / 1e6, m.snapshots()); }
    if m.state == State::Broken { eprintln!("stopped at 0x{:x}: {}", m.cpu.rip, m.why); std::process::exit(125); }
    std::process::exit(m.code);
}
