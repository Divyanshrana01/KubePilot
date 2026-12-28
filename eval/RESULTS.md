# Evaluation results

The summary table is in the [README](../README.md#improvement-log). This file covers the method, the uncertainty and the limitations.

## Step decisions (dev, 60 questions)

Paired bootstrap over questions, 95% CI. An interval that includes 0 means no demonstrated effect.

| Comparison | nDCG@5 change | Decision |
|---|---|---|
| naive → headings | -0.054 [-0.096, -0.014] | Reject. The heading is mostly one page-level breadcrumb repeated on every chunk, which probably makes chunks of the same page harder to tell apart. |
| naive → hybrid | +0.003 [-0.048, +0.054] | No ranking gain alone, but RAGAS context recall rises by 0.061 [+0.019, +0.114]. Keep. |
| dense + Voyage → hybrid + Voyage | +0.027 [+0.002, +0.055] | Small gain. BM25 finds extra candidates and the reranker sorts them. |
| naive → hybrid + MiniLM | +0.027 [-0.029, +0.081] | Not demonstrated. |
| naive → hybrid + BGE | +0.076 [+0.027, +0.127] | Works. Best option without an external API. |
| hybrid + BGE → hybrid + Voyage | +0.080 [+0.048, +0.112] | Voyage wins. |
| Voyage `rerank-2.5` → `rerank-3` | -0.003 [-0.018, +0.011] | A tie, also on the held-out set: -0.002 [-0.018, +0.015]. Switched, because `rerank-3` comes with 200M free tokens and `rerank-2.5` has none. |
| hybrid + Voyage → + HyDE | +0.004 [-0.010, +0.020] | Reject. |

| Generation comparison | Faithfulness | Answer relevancy | Decision |
|---|---|---|---|
| 3c → + CRAG, in-corpus | +0.000 [-0.016, +0.017] | -0.018 [-0.063, +0.016] | Neutral. It fell back to the web on 2 of 60 questions the docs could answer. |
| 3c → + CRAG, out-of-corpus (n=8) | +0.098 [-0.029, +0.306] | +0.204 [+0.010, +0.464] | Keep. |
| 3c → + Self-RAG, re-asking (6a) | -0.076 [-0.120, -0.036] | -0.055 [-0.086, -0.028] | Reject. |
| 3c → + Self-RAG, searching again (6b) | +0.009 [-0.018, +0.038] | -0.009 [-0.032, +0.007] | Reject. No gain for up to 2 extra rounds of search, answer and grading. |

**Why Self-RAG hurt, and the fix.** The original loop (6a) rewrote the question and asked again over the *same* chunks. It triggered on 30 of 60 questions, and on those faithfulness fell from 0.959 to 0.799. Nothing new was retrieved, and the rewrite could drift: a question about a "storage unit" became one about disposing of physical storage, and the model then declined to answer.

The loop now uses the refined question only to search for more chunks, and always answers the original question (6b). Faithfulness recovers by 0.083 [+0.042, +0.130] and answer relevancy by 0.046 [+0.015, +0.079]. It still doesn't beat having no loop, probably because step 3c already retrieves the right passages. Self-RAG stays off by default. The 6a code has been replaced, so that row can't be re-run from the current version.

## Latency (median per question)

| Stage | Seconds |
|---|---|
| Dense or hybrid retrieval | 0.23 |
| + MiniLM / BGE rerank (local, Apple Silicon) | 0.41 / 2.08 |
| + Voyage rerank | 0.77 (8 calls, excluding the free-tier wait) |
| Answer generation | 1.5 to 1.7 |
| Generation with CRAG / Self-RAG (6a) | 3.2 to 3.4 / 5.4 |

Voyage accounts without a payment method are capped at 3 requests per minute, so the app then **waits up to 20 s** between reranked queries. With a payment method, set `VOYAGE_RERANK_RPM=2000`.

### Whole request (`/query/stream`, 8 uncached questions back to back, median)

| | First words | Full answer |
|---|---|---|
| Before: steps one by one, 3 reranks per minute | 17.4 s | – |
| Now, run 1 / run 2 | 3.9 s / 3.7 s | 5.7 s / 4.9 s |

Most of the gain is the lifted cap. With questions 62 s apart, so that the cap never applied, the old version took 5.5 s to the first words and 7.2 s in full (5 questions).

## Method

- **Corpus:** the 47 Kubernetes docs in `seed/docs/true_data`, 1,301 unique chunks.
- **Questions** (`eval/bench_questions.json`): 19 of the original goldens that the corpus can answer, plus 84 drafted by GPT-4o from randomly sampled chunks, with weak ones removed. Each has a sentence-level reference answer. The random dev/test split was fixed before any step was run.
- **Retrieval labels** (`eval/qrels.json`): every chunk that any step ranked in its top 10 was graded 0, 1 or 2 by GPT-4o, once, and reused for all steps. 2 means the chunk contains the answer. Hit, Recall and MRR count only 2s, and Recall@5 is capped at 5 relevant chunks.
- **Answers:** GPT-4o, scored with RAGAS using GPT-4o-mini as the judge.
- `eval/bench.py` calls the production pipeline functions. The only behaviour it changes is that a failed rerank is retried instead of falling back to the unranked order.

## Limitations

- Most questions were generated from the corpus, so they are probably easier than real SRE questions. Absolute scores are optimistic; differences between steps are more trustworthy.
- Most questions, all reference answers and all labels are model-generated and have not been audited by a human yet.
- The held-out label pool comes from two systems and the dev pool from more, so Recall is not comparable *between* the two sets.
- Each answer step ran once. The intervals cover question sampling, not run-to-run variation in the model or judge.
- `rerank-3` was only compared on retrieval; the RAGAS answer scores are from `rerank-2.5`. That comparison also added 24 newly graded passages, which moved the held-out nDCG@5 of `rerank-2.5` from 0.894 to 0.886. The README table keeps the original figure.
- 47 clean documents is an easy haystack. Rerun the log if the corpus grows.

## Withdrawn results

The previously published table (naive 0.775 / 0.370 / 0.473 / 0.701, and so on) did not measure what it said:

1. **Wrong flag names.** Profiles set `enable_rerank` and `enable_hyde`, but the pipeline reads `rerank` and `hyde`. Unknown flags silently used the defaults, so "naive" ran *with* reranking and "+ HyDE" ran *without* HyDE. `tests/test_retrieval_flags.py` now guards this.
2. **Every chunk was indexed twice.** Point IDs were random, so seeding again duplicated the corpus (2,660 points). "Top 5" often held about 3 distinct passages. IDs are now derived from content.
3. **Unanswerable goldens.** `CrashLoopBackOff`, `OOMKilled`, `ErrImagePull` and the incident runbooks appear nowhere in the corpus.
4. **Keyword lists as reference answers**, which depressed context precision and recall.
5. **No noise documents.** The low scores were blamed on a "95% noise" corpus, but the index holds only the 47 real docs.
6. **Judge timeouts became NaN.** RAGAS telemetry blocked its own event loop. It is now switched off, and at most 1 score per step is missing.
