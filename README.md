# Haven

**An open-ended simulator for studying how AI residents live together.**

What happens when people with different interests remember the same exchange differently? Will a private arrangement survive a broken promise, a change of leadership, or the death of its founder?

Haven starts with a population on a modern island. Residents have limited time, food, energy, information, and access to shared resources. They choose their own aims. The simulator assigns no jobs, quests, government, or collective objective. An experiment can end without a shared rule ever forming.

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

For **autonomous residents**, set `DEEPSEEK_API_KEY` in your shell environment. The simulator reads the environment directly. API calls are billable. This example runs six residents for three days with tool development disabled.

```sh
python -m haven run --population 6 --days 3 --seed 17 --extensions off --db runs/island.db
```

The run produces three outputs.

| Path | Contents |
| --- | --- |
| `runs/island.html` | A self-contained replay. Open it in a browser. |
| `runs/island.db` | A SQLite archive with the world state and decisions needed to resume. |
| `runs/island-daily/` | One Markdown newspaper per completed day, with event IDs for each story. |

## Follow a resident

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
2. **Act on a personal view.** A resident sees local conditions, messages, recent outcomes, and available memories. They can move, communicate, handle resources, design objects, make plans, and request a later wake-up. All independent residents currently use DeepSeek Flash (`deepseek-flash`). A resident can use `recall` to search their own history and `lookup` to search public messages.
3. **Settle consequences.** Everyone decides from the same pre-round world. The engine settles contention in seeded order, checks consent and resource balances, then records what actually happened. A resident can try an unsupported operation on an item or device. The attempt costs a turn and produces a failure record without granting the item a new power.
4. **Reconsider.** Residents choose when to review their aims. They can also request an earlier review. Repeated actions and failed attempts can prompt one. A review cites a visible event and can keep, revise, retire, or replace the aim. Self-reported success carries no reward.

Residents can write a private prediction (`expect`) before acting. With long-term memory on, they can compare a recent attempt with one earlier success and one failure, including the time, place and object involved. Returning to a site can bring an old attempt back to mind. Residents can record their own explanations, revise them with new evidence or try the same thing again. The replay shows predictions alongside outcomes. Learning uses the existing decision and review calls.

The population can change. Two adults who each choose the other as a co-parent may have a child after a waiting period. Children depend on carers for food and begin making their own decisions at 18. Starvation and old age can lead to death. The archive keeps past events and relationships visible to the observer.

### What counts as evidence

Residents can make proposals, tell stories, mislead others or believe a rumor. A local listener sees the speaker's observable action outcome from the same round, including failed attempts. A remote reader gets the statement alone unless the speaker attaches a verified receipt with `message.proof`. The receipt discloses one of the speaker's own earlier successful physical operations to that message's audience. It gives no authority to the surrounding text. The replay shows the observer's view alongside the evidence available to each resident.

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

Regular decision times are 06:00, 12:00, and 20:00. A resident may combine a `plan` of up to six regular turns with an `after` deadline measured from the original decision. The deadline cancels remaining steps. When the plan ends early, the resident waits until the deadline. A direct message, a failed action, an empty food bag or a self-selected `watch_board` keyword can interrupt the schedule. Planned steps use no model calls. Extra wake-ups, reviews, corrections and newspaper editing can add calls.

Residents see the time until each upcoming regular turn. They may set `repeat` to run the same operation at that time for 1–30 more days, or set it to zero to cancel all routines. The engine settles each attempt afresh. Messages and consent are never copied. An interruption or a new goal review clears routines. Conversation while waiting no longer counts as a reason to trigger an extra review.

| Option | Effect |
| --- | --- |
| `--rounds N` | Advance by a number of settlement rounds, including event-driven wake-ups. Use in place of `--days`. |
| `--workers N` | Limit concurrent model requests. The default is four. |
| `--thinking` | Enable the model's thinking mode for resident decisions and reviews. |
| `--no-relationships` | Omit the relationship summary. Residents still observe interactions. |
| `--fixed` | Disable natural births and deaths. |

## Resident-requested tools

Residents can describe a capability they lack. With `--extensions review` (the default for model runs), a separate development step proposes and checks a tool. A maintainer must approve it before publication. `--extensions auto` allows automatic approval after validation. `--extensions off` records requests without starting development.

```sh
python -m haven extensions --db runs/island.db
python -m haven extensions --help
```

Python tools run in restricted Monty sessions. Development, execution of Python tools, and the full test suite require the dependency in `requirements.txt`. Fresh runs with extensions off, offline checks, and report generation use the standard library.
