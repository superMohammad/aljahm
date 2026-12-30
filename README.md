<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/media/logo-dark.png">
  <img src="docs/media/logo-light.png" alt="ALJAHM" width="150">
</picture>

# ALJAHM · الجَهْم

**A local AI that breaks into web apps on purpose — then proves every finding and writes the report.**

**English** · `عربي report built in`

![Python](https://img.shields.io/badge/Python-3.12+-3776ab?style=flat-square&logo=python&logoColor=fff)
![Ollama](https://img.shields.io/badge/Ollama-local_model-000?style=flat-square&logo=ollama&logoColor=fff)
![Runs offline](https://img.shields.io/badge/Runs-on_your_machine-34d399?style=flat-square)
![No cloud](https://img.shields.io/badge/No-cloud-71717a?style=flat-square)
![No framework](https://img.shields.io/badge/Backend-pure_stdlib-a78bfa?style=flat-square)

</div>

---

Point it at a website you own, in one plain sentence. It plans the attack, runs
real exploits, **proves** each one, throws away anything it cannot prove, and
hands you a finished report — all on your own computer, with no data leaving the
machine.

<div align="center">

<img src="docs/media/workflow.gif" alt="ALJAHM working through a job: read the task, think, run an exploit, read the result, get a finding rejected and fix it, pass a second-model review, score against ground truth, and write the report" width="100%">

<sub>Every step above is a real stage of the harness, with real output from a test against <a href="https://owasp.org/www-project-juice-shop/">OWASP Juice Shop</a>.</sub>

</div>

<br>

| | Result |
|---|:---:|
| **Vulnerabilities found and proven** across Juice Shop + DVWA | **32**, every one exploited |
| **DVWA modules broken into** | **13 / 14** · **0** false alarms |
| **Juice Shop flaws confirmed** | **14**, all with a working exploit |
| **Accuracy on the OWASP standard benchmark** | **96.6%** precision · **90.3%** recall |

---

## What it is

Most "AI security" tools either scan from a checklist or confidently make things
up. ALJAHM does neither. It is an **autonomous penetration tester** that behaves
like a careful human: it reasons about the target, tries an attack, looks at what
actually came back, and only keeps a finding once it has a working
proof-of-concept you could re-run yourself.

- **It runs on your machine.** The model is a local open-weights model on
  [Ollama](https://ollama.com). Nothing about your target is sent to a cloud.
- **It proves everything.** No finding survives without the exact request, the
  exact response, and a script that reproduces it. Unprovable guesses are dropped.
- **You watch it think.** The whole job is a live map — every thought, command,
  result, rejection and retry, as it happens.
- **It writes the report for you.** A clean PDF a human can hand to a client, in
  **English or Arabic** (right-to-left included).

## Watch it work

The job moves through eight simple steps. You saw them in the animation above:

1. **Read the task** — one sentence of plain English: *"test this site, prove what you find."*
2. **Think** — it plans the attack itself. No playbook is handed to it.
3. **Act** — it runs a real command against the live target.
4. **Observe** — it reads the real response and decides what it means.
5. **Check** — a strict validator reads the draft and **rejects** anything shaky (wrong counts, a finding with no real proof). The tester fixes it and tries again.
6. **Judge** — a second, stronger model independently reviews the work, so the tester never grades its own homework.
7. **Score** — results are measured against known answers, not marketing numbers.
8. **Report** — it writes the whole thing up, in two languages.

## What it actually found

These are real results against two public, deliberately-vulnerable practice
targets. Here is what a few of the findings mean **in plain words** — no security
background needed.

**On [OWASP Juice Shop](https://owasp.org/www-project-juice-shop/) — 14 confirmed flaws, every one proven with a working exploit:**

> 🔴 **A stranger can become the site's administrator — with no password.**
> The site hands out signed "ID cards" (tokens), but it also accepts a *fake,
> unsigned* one. ALJAHM forged an admin card for free, walked in, and read **every
> user's secret security answer** — the exact thing used to reset passwords. That
> is a full takeover of every account on the site.

> 🔴 **Logging in as admin by typing a few symbols into the email box.**
> A classic SQL injection: no real password is ever needed.

**On [DVWA](https://github.com/digininja/DVWA) — 18 vulnerabilities confirmed across 13 of its 14 modules, 0 false alarms (100% precision when re-checked live):**

> 🔴 **It made the server run its own commands.** ALJAHM got the machine to reveal
> its identity (`uid=33 www-data`) — the foothold an attacker uses to take the
> whole server.

> 🔴 **It emptied the user database** — every username and password — and **read
> the server's private system files** through a second flaw.

The point isn't the jargon. The point is that a small model, running on one
desktop, confirmed **32 vulnerabilities across the two targets** — the kind of
problems that get real companies breached — and **proved every single one**.

## How accurate is it?

Finding bugs is easy if you don't mind being wrong. The hard part is being
**right**. So we ran ALJAHM against the [OWASP Benchmark](https://owasp.org/www-project-benchmark/) —
an industry-standard test of genuinely vulnerable endpoints mixed roughly
half-and-half with safe look-alikes built to fool scanners.

| Measure | Score | What it means |
|---|:---:|---|
| **Precision** | **96.6%** | When it calls something vulnerable, it's right ~29 times out of 30 |
| **Recall** (true-positive rate) | **90.3%** | It catches roughly 9 of every 10 real vulnerabilities |
| **False-alarm rate** | **4.8%** | It almost never cries wolf |
| **OWASP Benchmark Score** | **0.86** | The benchmark's single headline number (higher is better) |

<sub>Balanced sample of OWASP BenchmarkJava v1.2 (52 endpoints scored, ~50/50 vulnerable vs. safe). Confusion matrix: 28 true / 1 false positive, 20 true / 3 false negatives. The host reads the answer key to pick and grade cases, so treat these as a descriptive pilot, not a blind certification.</sub>

## The report it writes

No copy-paste, no cleanup. ALJAHM produces a finished PDF — cover, plain-language
summary, findings at a glance, and every finding with its request, response and
proof. Here is a real one, cover to last page of evidence:

<div align="center">
<img src="docs/media/report.gif" alt="Every page of a real ALJAHM penetration test report: cover, executive summary, findings at a glance, and each finding with its request, response and proof-of-concept" width="70%">
</div>

<sub>The complete report, page by page. Every report also comes in a full Arabic edition.</sub>

## Run it

You need [`uv`](https://docs.astral.sh/uv/), [Ollama](https://ollama.com), and
`bubblewrap` (`sudo apt install bubblewrap`). A GPU with ~24 GB of memory is
recommended for the model.

```bash
# 1. Get the model (open weights, runs locally)
ollama pull orcarouter/Qwen3.8-27B-Uncensored

# 2. Clone and start
git clone https://github.com/superMohammad/aljahm.git
cd aljahm
./start.sh

# 3. Open the workspace
#    → http://localhost:8765
```

Pick the **Pentest agent**, paste a target you are authorized to test, and press
**Start**. Watch the map fill in, then download the report.

> ⚠️ Only point it at systems you own or are explicitly authorized to test. In
> this build, commands run on the host with network and filesystem access — run
> only jobs and targets you trust.

<details>
<summary><b>Optional — score it yourself against the OWASP Benchmark</b></summary>

```bash
scripts/setup_benchmark.sh          # clone, build and serve BenchmarkJava locally
./start.sh                          # in another terminal (harness on :8765)
python -m aljahm.benchmark.run \
    --app http://localhost:8765 --data ./data \
    --ground-truth ~/BenchmarkJava/expectedresults-1.2.csv \
    --crawler ~/BenchmarkJava/data/benchmark-crawler-http.xml \
    --out ./benchmark_results --size 100 --seed 1337
```

It writes `benchmark_results.json` and a scored PDF. Use `--size 2740` for the
full benchmark.
</details>

<details>
<summary><b>What's in the repo</b></summary>

| Path | What |
|---|---|
| `aljahm/` | the harness: the job loop, the model client, the live web workspace and the report builder |
| `agents/` | one `.md` file per agent — the pentester and the benchmark prober. Copy one to make your own |
| `skills/` · `checks/` · `plugins/` · `prompts/` | the file-driven extension system: add a file, the next job picks it up, no restart |
| `aljahm/benchmark/` | the OWASP Benchmark scorer |
| `aljahm/measurement/` | offline, after-the-fact audit and independent scoring |
| `docs/` | the images in this README |

The backend is pure Python standard library (no web framework); the frontend is
vanilla JavaScript (no build step). See `CLAUDE.md` for the architecture in depth.
</details>

## Development

```bash
uv run --no-dev python -m unittest discover -s tests -p 'test_*.py'
uv run mypy && uv run ruff check .
```

## The team

A capstone project by:

- **Mohammad Almalke**
- **Yasser Altayari**
- **Abdullrahman Almuharib**

<div align="center">
<sub>ALJAHM · الجَهْم — built to run on your own machine.</sub>
</div>
