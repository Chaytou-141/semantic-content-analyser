# Offline LLM judge pilot

This is a separate evaluation script, not an application feature. It uses the frozen Phase 3D top-five union for four search questions and three internal-link sources, plus the top-ten union of saved overlap pairs. The local authorised `runtime/phase3c/corrected30/prepared.json` cache supplies article text. A fresh checkout lacks this cache and cannot run the pilot until the authorised local cache is restored. The script checks the 30 body hashes against the frozen review set before judging. It sends up to 6,000 characters from each article per example; this is a context limit, so some judgements can be incomplete. No website fetching or MiniLM inference occurs.

Use an OpenAI model that supports Responses API structured JSON output. Set `OPENAI_JUDGE_MODEL` and `OPENAI_API_KEY` in your **local terminal environment only**. The key is read only immediately before calls; neither prompt nor output includes it. The script uses the project's existing development `httpx` dependency; the production image is unchanged. Article text is sent to OpenAI when you run the real pilot, so confirm you are authorised to send it. Do not add private client data to this dataset.

Preview a 20-example pilot with two judgements per example:

```powershell
$env:OPENAI_JUDGE_MODEL = "<your-compatible-model>"
python -m scripts.llm_judge --task all --limit 20 --repetitions 2 --max-requests 40 --max-tokens 200000 --dry-run
```

To make the calls, set `OPENAI_API_KEY` locally and run the same command without `--dry-run`. It shows pending request count and a conservative input estimate, then requires typing `YES`. `--yes` bypasses only that confirmation. The hard limits are 300 requests, 300,000 reserved tokens; the defaults are lower. The estimate uses characters/3 and is **not** a tokenizer count or billing quote. Keep pilot output under ignored `runtime/`; raw responses may contain article excerpts. The JSONL file is resumable for the same model/rubric/dataset; the adjacent `.report.json` contains aggregate results and disagreement IDs. Keep raw output private.

Three separate rubrics use 0–3 ordinal scores, a categorical decision, confidence and a short text-grounded reason. The prompt does not contain MiniLM/TF-IDF scores, previous ranking positions or human labels. For overlap, article order is deterministically randomised by dataset hash and repetition. The model may still infer subject matter from titles and content. Multiple judgements are aggregated by majority vote and median score; ties and unsure votes remain unresolved. The script does not replace human labels.

Only the 14 reported user decisions after AI screening can serve as limited comparison labels; 45 AI-assisted assessments are excluded. This is **not** independent ground truth. Accuracy, macro precision/recall/F1, Cohen's kappa and confusion matrix appear only when comparable resolved labels exist. Spearman is unavailable for this corpus because there is no complete human ordinal ranking. Overlap has no comparable binary human label set. Self-consistency measures identical decisions across repeats, not truth. Prompt bias, shared model-family bias, truncated article context, correlated repeats, nonindependent human review and small samples limit interpretation. Inspect disagreements manually; do not tune the live ranking from pilot results alone.

The JSONL records model, rubric version, UTC timestamp, dataset hash, anonymised example ID, repetition, raw structured Responses API result and validated judgement. Failed calls get a typed error entry and can be retried on the next run. HTTP failures record only the status and short error identifiers, never the response message or body, and the command exits with a failure status. A written report does not by itself prove a judgement succeeded. No API calls occur in tests or CI.
