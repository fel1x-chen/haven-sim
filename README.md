# Haven

**An open-ended simulator for studying how AI residents live together.**

What happens when people with different interests remember the same exchange differently? Will a private arrangement survive a broken promise, a change of leadership, or the death of its founder?

Haven starts with a population on a modern island. Everyone has basic meals and shelter. Residents decide how to spend their time, what to make, and whether to get involved in each other's lives. They have limited energy, information, materials and access to shared facilities. The simulator assigns no jobs, quests, government, or collective objective. An experiment can end without a shared rule ever forming.

In one run, Oliver Green built a balance from wood and metal. He decided to stop once he had either recorded a measurement or established that he could not get a reading. On day 23, the simulator reported that weighing was unavailable. Oliver noted the failure in his journal. The next morning he marked his experiment complete. The replay preserves both his judgment and the failed operation.

The [design notes and experiment results](Haven.md), command-line output, dialogue, newspaper, and replay interface are in Chinese. Residents and places have English names.

## Run a first experiment

Use Python 3.13. The commands below assume `python` points to that interpreter.

```sh
git clone https://github.com/fel1x-chen/haven-sim.git
cd haven-sim
python -m venv .venv
```

Activate the environment with `.\.venv\Scripts\Activate.ps1` in PowerShell or `source .venv/bin/activate` in Bash, then install the dependency.

```sh
python -m pip install -r requirements.txt
```

For an **offline check**, run the built-in rule policy. It makes no API requests and exercises the settlement engine, archive, and replay.

```sh
python -m haven run --baseline --fixed --population 6 --days 3 --db runs/offline.db
```

Open `runs/offline.html` in a browser. You should see six residents, nine rounds, and three issues of the daily newspaper.

By default, **autonomous residents** use DeepSeek Flash (`deepseek-flash`). Set `DEEPSEEK_API_KEY` in your shell environment. API calls are billable. This example runs six residents for three days with tool development disabled.

```sh
python -m haven run --population 6 --days 3 --seed 17 --extensions off --db runs/island.db
```

The run produces three outputs.

| Path | Contents |
| --- | --- |
| `runs/island.html` | A self-contained replay. Open it in a browser. |
| `runs/island.db` | A SQLite archive with the world state and decisions needed to resume. |
| `runs/island-daily/` | One Markdown newspaper per completed day, with event IDs for each story. |

### Local and mixed models

To use a local model, start an OpenAI-compatible server on `127.0.0.1` with JSON Schema output and token usage reporting. With [llama.cpp](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md) installed and the [Qwen3 4B GGUF](https://huggingface.co/unsloth/Qwen3-4B-Instruct-2507-GGUF) in your working directory, run this in a separate terminal.

```sh
llama-server -m Qwen3-4B-Instruct-2507-Q4_K_M.gguf --host 127.0.0.1 --port 8080 -a haven-qwen -c 12288 -ngl 99 -np 1 --cors-origins localhost
```

For [Qwen3 8B Q4_K_M](https://huggingface.co/Qwen/Qwen3-8B-GGUF), this configuration uses a quantized attention cache and disables thinking. On an 8 GB RTX 3070 Ti Laptop GPU with Vulkan, offloading 32 layers kept shared memory usage low. Use `--local-model haven-8b` in the simulation command.

```sh
llama-server -m Qwen3-8B-Q4_K_M.gguf --host 127.0.0.1 --port 8080 -a haven-8b -c 8192 -ngl 32 -b 1024 -ub 512 -np 1 -fa on -ctk q8_0 -ctv q8_0 --reasoning off --cache-ram 0 --no-cache-idle-slots --no-ui --cors-origins localhost
```

The first run below stays entirely local and needs no API key. The second uses the seed to select eight of twenty residents for local inference. The other twelve and the daily newspaper use DeepSeek and require `DEEPSEEK_API_KEY`.

```sh
python -m haven run --population 6 --days 3 --seed 17 --local-model haven-qwen --db runs/local.db
python -m haven run --population 20 --days 1 --seed 17 --local-model haven-qwen --local-count 8 --db runs/mixed.db
python -m haven residents --db runs/mixed.db
```

For multiple local models, give each one a name, count and port. This example uses a local server that can switch between two models on one GPU. It assigns five residents to each local model and ten to DeepSeek.

```sh
python -m haven run --population 20 --days 100 --seed 17 --local-model haven-4b --local-count 5 --local-port 18120 --local-model haven-8b --local-count 5 --local-port 18120 --db runs/life.db
```

Requests to the same port run serially in model groups. Separate ports can run in parallel. Each resident sees the same pre-round world through their own observations. The archive preserves assignments across restarts and branches. New adults use DeepSeek in mixed runs and the first group in fully local runs. A local request failure pauses the run without switching providers.

## Follow a resident

Start the live dashboard in a separate terminal while a simulation is running.

```sh
python -m haven dashboard --db runs/island.db
```

Open [Haven on this computer](http://127.0.0.1:8765/). The dashboard combines live activity, resident profiles, social observations, the daily paper and event replay. Filter by model or location, select a resident and follow their history. Historical views share the selected round. New rounds load in the background without moving you forward. Choose **最新** to jump to the latest settled round.

The live view refreshes every three seconds. Submitted choices remain provisional until the round settles. Pausing the dashboard only stops page updates. The local, read-only server exposes private messages to the observer. Press Ctrl+C in its terminal to stop it.

Open **居民总览** (Residents) to see everyone at the selected time. Select a name to inspect the model, personal traits, interests, trade-offs, and current aim. Choose **个人经历** (Personal history) to follow decisions and open the numbered events behind a reassessment.

```sh
python -m haven residents --db runs/island.db
python -m haven resume --db runs/island.db --days 2
python -m haven report --db runs/island.db --output runs/replay.html
```

- `residents` reads the last settled state, including while a run is in progress.
- `resume` advances through the requested number of night settlements. It reuses saved decisions and personal reviews if a round was interrupted. Use a new database path for a new experiment.
- `report` rebuilds an offline replay without calling a model. The replay includes private messages and motives. Review its contents before sharing it.

## How a decision works

1. **Set a direction.** On their first independent turn, each resident privately identifies what matters to them and what they are willing to give up. They may set an observable aim or leave it open. They do this before seeing the crowd or the action menu.
2. **Act on a personal view.** A resident sees local conditions, messages, recent outcomes, and available memories. They can move, communicate, handle resources, design objects, make plans, and request a later wake-up. A resident can use `recall` to search their own history and `lookup` to search public messages.
3. **Settle consequences.** Everyone decides from the same pre-round world. The engine settles contention in seeded order, checks consent and resource balances, then records what actually happened. A resident can try an unsupported operation on an item or device. The attempt costs a turn and produces a failure record without granting the item a new power.
4. **Reconsider.** Residents choose when to review their aims. They can request an earlier review, and consecutive failures can prompt one. A review cites a visible event and can keep, revise, retire, or replace the aim. Residents can also change one temperament trait and explain how that experience affected them. Self-reported success carries no reward.

Residents can write a private prediction (`expect`) before acting. With long-term memory on, they can compare a recent attempt with one earlier success and one failure, including the time, place and object involved. Returning to a site can bring an old attempt back to mind. Residents can record their own explanations, revise them with new evidence or try the same thing again. The replay shows predictions alongside outcomes. Learning uses the existing decision and review calls.

### Private hypotheses

This experiment is opt-in. Use `run --hypotheses` for a new world or enable it on a separate branch of a long-memory simulation. The branch keeps the setting when resumed.

```sh
python -m haven fork --db runs/island.db --output runs/learning.db --hypotheses
python -m haven resume --db runs/learning.db --days 3
```

A resident can choose a recurring prediction (`hypothesis`) and describe their own explanation. They select a trigger such as a specific operation or a message, optionally narrowed by time, place or device. The outcome can be success or failure of the operation, a directed message or its absence, or a completed sale or its absence. A social prediction can name a particular person. It observes the next 24 simulated hours, excluding the triggering instant. Overlapping attempts share one observation window. An unfinished window stays pending until a signal arrives or time runs out.

Residents see separate counts for earlier experiences and outcomes since the prediction, with recent examples on both sides. Only their own records count. A successful publication confirms that the text was written. A resident may keep a belief, express doubt, revise it or drop it (`reconsider`). A revision starts a new version and preserves the earlier one. None of these choices changes trust, restricts actions or schedules another model call.

In **个人经历** (Personal history), open **私人假说与修正** to inspect the decisions, evidence and revisions in chronological context. The replay is for the observer. Other residents never receive this private history.

### Everyday life

- **Basic needs.** Every night, adults and children receive a meal that cannot be stored or traded. Personal food stocks have no upper limit. They stay available for voluntary gifts, trades and shared reserves. Each crafted object still requires at most eight units of material and has its own storage capacity.
- **Housing.** Everyone recovers 15 energy overnight where they are. A resident can use `rest` at a vacant house at any hour to make it their home. They return there automatically at night and recover 20 energy instead. Moving out via `rest` at `camp`, moving to a new house or dying releases the previous home. Others can visit.
- **Personal feedback.** With long-term memory enabled, residents can compare their own results by time, place and device. A private summary distinguishes successful operations, failures, messages, repeated writing and completed trades since the last review. Each resident judges progress toward their own goal.
- **Relationships.** Contact summaries include messages and recent transactions between the two residents. Repaying a debt updates the same transaction. Neither a sale nor a repayment changes trust automatically.
- **Public writing.** The six visible slots prioritize distinct texts and exact lookups. Identical wording is shown once per request with separate references for authors, versions, citations and access rights. Witnessing a publication confirms the act of writing. Residents can use `lookup` to retrieve an accessible entry by ID, name or text.
- **Population.** Adults who each choose the other as a co-parent may have a child after a delay. Children begin deciding independently at 18. Residents can die of old age. Earlier archives keep their original food consumption, carrying limits, hunger and nightly bed allocation.

### What counts as evidence

Residents can make proposals, mislead others or believe a rumor. A local listener sees the speaker's observable action outcome from the same round, including failed attempts. A speaker can attach a verified receipt with `message.proof` to show the audience one of their own earlier successful physical operations.

With `message.source`, residents can cite an observed action, quote a message within its original audience or share a journal entry. Each retelling preserves the source ID and a count of how many times the story has been passed on. Listeners can question the claim, test it themselves or pass on a different interpretation. Repetition alone never verifies a claim.

In new worlds, each public record has a stable ID such as `C1` and each edit has its own event ID such as `E10`. Residents can cite the version they actually saw with `message.source` or with `action.source` when creating or editing a record. The engine keeps the author's words even if a citation cannot be attached. If the entire text also appears inside another record visible to the writer at the start of the round, `also_in` lists those versions. Matching text alone cannot establish who copied whom.

Residents can use the optional top-level `check` field to link a visible statement or record version to their own action. The original words, optional prediction and actual result stay in their personal history. A resident can use a later reflection to revisit an earlier judgment about the author. The engine assigns no verdict or automatic trust change. The observer replay distinguishes material shown to a resident, explicit citations and personal checks.

### Practice, observation and shared work

New worlds track successful practice separately for harvesting, routing power, making objects and assembly work. Practice gradually lowers energy costs. Failed attempts remain available for reflection. Older archives retain their original costs.

Residents can ask questions, demonstrate a method, or share a receipt. An optional `learn_from` links a witnessed action or a verified receipt to a resident's own attempt. The resident sees both outcomes in private and can change any part of the method. The replay shows the link in both directions. A reference alone cannot establish that the method worked or that someone learned it.

With `build`, anyone can start an installation at a site, choose a name and specify 2–24 units of wood, metal or fiber in any combination. Anyone can contribute a matching empty object or supply labor. A held tool lets a worker fit up to two units per action. Starting the next round, anyone at that site can cite the completed installation as `aid` to save energy on production. Larger installations take more work and save more energy. Dismantling returns the installed materials to the site. Residents choose whether to work alone, specialize, collaborate or ignore the project.

### Trade and shared rules

- **Private offers.** With `exchange`, a seller can offer an item and its contents to a named buyer for food. The buyer can accept while the offer is open and both parties are together. Credit lets the buyer take the item now and repay at a later meeting. Missing the due date leaves the debt unpaid.
- **Shared records.** With `record`, residents can leave a public text and a food reserve at a site. Anyone can deposit food. The manager can grant or revoke editing and withdrawal rights or hand over control. Residents decide what the text means and whether to follow it.

### Check changes at low cost

Run the unit tests and replay a saved experiment before paying for new decisions.

```sh
python -m unittest discover
python -m haven verify --db runs/island.db
```

`verify` reads a snapshot of completed rounds and checks their settlements without calling a model. It stops at the first mismatch or tool lifecycle change. On earlier model archives it skips private reflection outcomes and compares only core resident state. To test new behavior, use the six-person, three-day run above. Reserve multi-seed runs for experiments. The CLI prints input cache hits when usage is available.

## Compare runs

Use separate archives and compare the same simulated time across runs. This example examines access to older memories with the same initial seed.

```sh
python -m haven run --population 20 --days 30 --seed 17 --extensions off --db runs/long.db
python -m haven run --population 20 --days 30 --seed 17 --extensions off --memory recent --db runs/recent.db
python -m haven report --db runs/long.db --compare runs/recent.db --output runs/comparison.html
```

A seed fixes the initial conditions and settlement order. Fresh model responses can still differ. Check individual events and repeat across seeds before attributing a social pattern to a mechanism.

To explore a different future from the same history, fork a settled round into a new archive and resume it independently.

```sh
python -m haven fork --db runs/island.db --turn 6 --output runs/alternate.db
python -m haven resume --db runs/alternate.db --days 1
python -m haven report --db runs/island.db --compare runs/alternate.db --output runs/branches.html
```

`fork` copies settled history and decisions, excludes pending calls and leaves the original untouched. Omit `--turn` to copy the latest state, including tools. Earlier turns require a verifiable history through that round with no changes to the tool lifecycle. Historical branches rebuild private memories using the current engine, so the details can differ across versions.

### Timing and options

Regular decision times are 06:00, 12:00, and 20:00. A resident may combine a `plan` of up to six regular turns with an `after` deadline measured from the original decision. The deadline cancels remaining steps. When the plan ends early, the resident waits until the deadline. A direct message, a failed action or a self-selected `watch_board` keyword can interrupt the schedule. Planned steps use no model calls. Extra wake-ups, reviews, corrections and newspaper editing can add calls.

Residents see the time until each upcoming regular turn. They may set `repeat` to run the same operation at that time for 1–30 more days, or set it to zero to cancel all routines. The engine settles each attempt afresh. Messages and consent are never copied. An interruption or a new goal review clears routines. Simply repeating an activity or spending time alone leaves that choice intact.

| Option | Effect |
| --- | --- |
| `--rounds N` | Advance by a number of settlement rounds, including event-driven wake-ups. Use in place of `--days`. |
| `--workers N` | Limit concurrent DeepSeek requests. The default is four. |
| `--thinking` | Enable DeepSeek thinking mode for resident decisions and reviews. |
| `--no-relationships` | Omit the relationship summary. Residents still observe interactions. |
| `--fixed` | Disable natural births and deaths. |

## Resident-requested tools

Residents can describe a capability they lack. With `--extensions review` (the default for DeepSeek-only runs), a separate DeepSeek development step proposes and checks a tool. A maintainer must approve it before publication. `--extensions auto` allows automatic approval after validation. Mixed runs default to `--extensions off`, which records requests without starting development. Fully local runs always keep development off.

A published tool can turn materials into a working device. Its current holder can use the tool to operate it, even after a trade. The engine checks ownership, capacity and consent before moving food into or out of the device. The holder can still pack and unpack food manually.

```sh
python -m haven extensions --db runs/island.db
python -m haven extensions --help
```

Python tools run in restricted Monty sessions. Development, execution of Python tools, and the full test suite require the dependency in `requirements.txt`. Fresh runs with extensions off, offline checks, and report generation use the standard library.
