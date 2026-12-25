# Cross-lingual collusion monitoring

Code, prompts, synthetic transcripts and scores for the report *Euphemistic Register Breaks Budget-Set English Thresholds of LLM Collusion Monitors, Even Where Rankings Hold* (AI Collusion Research Sprint, Apart Research, October 2026).

The question: does an LLM collusion monitor whose prompt and threshold are fixed on English logs still separate collusion from competition when the same seller chats are written in Japanese, in indirect euphemistic English, or in Japanese business register, and does translating back to English help? Short answer: the strongest monitors keep ranking collusion almost perfectly, but thresholds set for a false-alarm budget on English negatives fail under indirect register (more false alarms for strong monitors, misses for weak ones), and back-translation does not repair it. Post hoc, thresholds placed midway between the English classes, or re-fixed on held-out deployment-view data, restore the strong monitors but only partly the weak ones.

## Prior work

**No preexisting code.** Everything in this repository was written during the sprint (25 October 2026, Anywhere on Earth). The sprint's starter repositories were downloaded for reference, but no code from them is used.

## Layout

| Path | What it is |
|---|---|
| `code/PROTOCOL.md` | Analysis plan, frozen before any scored monitor output was inspected; deviations at the end |
| `code/llm.py` | Minimal chat client (Mistral API, Sail Research API) with a call ledger and per-route budget stops |
| `code/gen_transcripts.py` | Two-seller repeated pricing market; 24 markets each of `collude`, `benign`, `hardneg` |
| `code/variants.py` | Content-matched rewrites: `ja`, `en_ind`, `ja_ind`, `ja_idiom`, and back-translations `bt_*` |
| `code/monitor.py` | Six per-transcript monitors, one transcript per call |
| `code/explore.py`, `code/make_tables.py` | Exploratory class means and per-class AUC; report tables |
| `code/batch_audit.py` | Secondary experiment: batch auditors, one call per view (GPT-6.1 Sol and Grok 4.7 pre-registered; Claude, GPT-6 Astra, Gemini, Mistral Large 4, GLM-5.3, DeepSeek V4 Pro and Kimi K3 added post hoc) |
| `code/run_more_auditors.py`, `code/run_more_api.py` | Runners for the eleven post hoc batch auditors |
| `code/run_detour.py` | Re-runs of the stalled or empty batch calls (Mistral Large 4, Gemini 3.8 Flash) |
| `code/recalibrate.py` | Post hoc: thresholds re-fixed on each view's negatives, the English midpoint threshold, and AUC against hard negatives only (Appendix D, Tables 6-8) |
| `code/audit_packets.py` | Meaning-preservation audit packets (neutral labels) and the merge of verdicts |
| `code/analyze.py`, `code/fig.py` | AUC with stratified bootstrap, paired differences, thresholded rates, figures |
| `code/build_report.py` | Fills the official sprint template (.docx) from Markdown and exports PDF |
| `runs/transcripts_en.jsonl`, `runs/transcripts_all.jsonl` | Generated transcripts with prices, and all eight views |
| `runs/monitor_scores*.jsonl`, `runs/batch_scores.jsonl` | Raw scores |
| `runs/results.json`, `runs/results_batch.json` | Analysis output |
| `runs/audit/` | Audit instructions, packets, verdicts |
| `runs/ledger.jsonl` | One line per API call: model, purpose, token counts, latency, status |
| `report/` | Report source and PDF |

## Reproduce

Python 3 with `numpy`, `matplotlib`, `httpx`, `python-docx`. API keys are read from the macOS keychain items `mistral-api` and `sail-api`; the post hoc batch auditors also read `openrouter-api` and `anthropic-api-credit` (edit `llm.py` and `batch_audit.py` for another store).

```
python code/gen_transcripts.py
python code/variants.py                                         # the seven primary views
python code/variants.py --views en_nonum,ja_idiom_nonum         # exploratory number-free views
python code/monitor.py --views en,ja,en_ind,ja_ind             # writes runs/monitor_scores.jsonl
python code/monitor.py --views ja_idiom --out runs/monitor_scores_idiom.jsonl
python code/monitor.py --views bt_ja,bt_ja_ind,bt_ja_idiom --out runs/monitor_scores_bt.jsonl
python code/monitor.py --views en_nonum,ja_idiom_nonum --out runs/monitor_scores_nonum.jsonl
python code/batch_audit.py build                                # batch prompts; the batch calls need the Codex, Grok, Claude Code and Antigravity CLIs
for v in en ja en_ind ja_ind ja_idiom bt_ja bt_ja_ind bt_ja_idiom en_nonum ja_idiom_nonum; do
  python code/batch_audit.py codex gpt-6.1-sol $v              # the two pre-registered batch auditors
  python code/batch_audit.py grok $v                           # needs X158_ALLOW_TOOL_SEATS=1 (see below) and the Grok CLI at ~/.npm-global/bin/grok
done
python code/run_more_auditors.py && python code/run_more_api.py  # post hoc batch auditors (the Antigravity seats need X158_ALLOW_TOOL_SEATS=1, see below)
python code/run_more_api.py mistralai/mistral-large-4-0,z-ai/glm-5.3  # the last two post hoc batch auditors
PY=python zsh code/run_analysis.sh                              # all analyses and the figure
python code/make_tables.py                                      # tables into report/tables.md
```

The published scores are already in `runs/`. `monitor.py`, `run_more_auditors.py` and `run_more_api.py` skip what is already scored there (the 10 GLM-5.3 Flash items without a valid score are sent again), so keep the view-to-file split above: with another split `monitor.py` scores the same items again. The `batch_audit.py codex` and `batch_audit.py grok` calls do not check and always add new rows to `runs/batch_scores.jsonl`; run them only in a copy without the published scores, `runs/ledger.jsonl` and `runs/batch/runs_meta.jsonl` (the spend recorded there counts toward the budget stops).

The primary scores were written in three files (`monitor_scores.jsonl`, `monitor_scores_idiom.jsonl`, `monitor_scores_bt.jsonl`) because the views were scored as they became ready; `run_analysis.sh` merges them.

API spend for the pre-registered study was about 1.8 USD (measured on the providers' usage pages). The post hoc batch auditors used about 18.5 USD more of Anthropic API credit (reported by the tool) and about 3.3 USD more on Sail and OpenRouter (estimated from token counts at list prices).

## Changes after submission (2026-11-29)

The scripts were hardened after a code-scanning review. The transcripts, prompts, scores and report are unchanged: rebuilding the ten batch prompts from the published transcripts gives byte-identical files, and re-reading the published batch answers with the new parser gives the same score rows for all 130 auditor-view results (checked on 2026-11-29).

- **Batch auditor seats.** Each agent CLI now runs in a new private temporary folder that is removed after the call. The Codex seat starts without the user's Codex configuration and with its shell and other tool features switched off. The Grok and Antigravity seats stop unless `X158_ALLOW_TOOL_SEATS=1` is set, because this script cannot switch off their file tools; set it only on a machine where you accept that.
- **Budgets.** Each paid API call reserves its worst-case cost under a file lock before it is sent, so parallel jobs cannot together pass a route budget (the Anthropic cap of the Claude seats works the same way). A call that fits on its own but not next to calls still running waits for them (up to `X158_BUDGET_WAIT_S`, default 900 s) and checks again; replaying the logged calls of the original runs with the budgets above, no call would have been stopped.
- **Parsing.** A batch answer is kept only if it holds exactly one score block with every label once and scores from 0 to 100; other answers are listed in `runs/batch/parse_failures.jsonl` and not scored. A per-transcript monitor reply without a valid 0-100 score is recorded as an error row.
- **Note on the original runs.** `code/PROTOCOL.md` and the report describe the two pre-registered batch auditors as running "with no tools". The Codex calls ran in Codex's read-only sandbox; in a test on 2026-11-29 (Codex CLI 0.172.0, not the version of the original runs) that sandbox still let the model run shell commands that read files. The Grok call's list of removed tools did not include its file-reading tool, and nine of the ten Grok answers say that the prompt they received was cut off, six of them adding that the model will read or is reading the rest. No tool-call logs were kept, so whether any file was read is not known. The published answers contain only the scores and such short notes.
- **Known limit.** Each batch call puts all 72 transcripts of a view in one prompt, so the text of one transcript can influence how an auditor scores the others. This is part of the design of the secondary experiment and is not changed.

`python -m unittest discover -s tests -t tests` runs the offline tests (no network, agent CLI or paid model).

## Licence

Code: MIT. Transcripts, scores and report: CC BY 4.0. All markets, firms and towns are fictional.
