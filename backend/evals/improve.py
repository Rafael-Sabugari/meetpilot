"""An agent that makes the copilot's answers sound more natural, one tested step at a time.

    cd backend && uv run python -m evals.improve --rounds 2

Each round:
1. Answers every evaluation case with the current speaking-style rules
   (app/ai/style_rules.txt) and scores them (rules + judge, incl. "human").
2. Shows the weakest answers to an optimizer model, which rewrites ONLY the style rules.
3. Answers the same cases with the candidate rules, and a judge compares old vs new answer
   for each case blind (random order): which sounds more like a real person, while staying
   correct, faithful to the profile and complete?
4. Keeps the candidate only if it wins clearly and breaks no rule that the current one kept.

Nothing is changed in the app: the best rules are written to evals/reports/ for review, and
applied by hand (copy over app/ai/style_rules.txt) after reading them.
Cost: about US$0.30 per round with Sonnet.
"""

import argparse
import asyncio
import json
import random
from datetime import datetime
from pathlib import Path
from typing import Any

from app.ai import copilot
from app.core.config import Settings
from app.providers.llm.base import LLMError, LLMProvider
from app.providers.llm.factory import make_llm_provider
from evals.run import HERE, Case, feedback_cases, load_cases, run_case, score

PAIR_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "winner": {"type": "string", "enum": ["A", "B", "tie"]},
        "why": {"type": "string"},
    },
    "required": ["winner", "why"],
    "additionalProperties": False,
}

PAIR_JUDGE = """Two suggestions (A and B) for what ONE person should say out loud next in a live call. Pick the one a demanding listener would prefer: it must sound like a real, experienced person talking spontaneously (natural rhythm and words, no AI tells, right length), AND be correct, faithful to the profile (no invented facts) and answer what was asked. If one invents facts or misses the question, the other wins. "tie" only when they are equally good. why: one short sentence in Portuguese."""

STYLE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"rules": {"type": "string"}, "changes": {"type": "string"}},
    "required": ["rules", "changes"],
    "additionalProperties": False,
}

OPTIMIZER = """You improve the speaking-style rules of a meeting copilot. The copilot writes the exact words ONE person will say out loud in job interviews and work meetings (Brazilian Portuguese or English). Goal: answers that sound like a real, experienced person talking spontaneously, never like an AI or a text being read.

You get the current rules and the weakest answers they produced, with the judge's comments. Rewrite the rules so those problems stop, keeping everything that already works.

Constraints:
- Return the complete rules text (it replaces the old one). Keep it compact: say each idea once, concretely; prefer showing what natural speech does over long lists of bans.
- Keep the placeholder {tone} exactly once (the tone description is inserted there).
- Keep: first person; no headings, bullets or meta comments; no praise openers or "want more?" closers; length sized to the question (quick ones short, design or multi-part ones fuller, answer every part); core point first; spoken transitions for longer answers.
- Do not add rules about facts, grounding or the transcript (other rules cover them).
- changes: 2-4 short bullet points in Portuguese saying what you changed and why."""


async def answer_all(
    llm: LLMProvider, judge: LLMProvider, profile: str, cases: list[Case]
) -> list[dict[str, Any]]:
    out = []
    for case in cases:
        out.append(await run_case(llm, judge, profile, case))
    return out


def weakest(rows: list[dict[str, Any]], n: int = 6) -> str:
    def key(r: dict[str, Any]) -> float:
        j = r["judge"]
        failed = sum(not c.ok for c in r["checks"])
        return int(j.get("human", 3)) + int(j.get("spoken", 3)) - failed

    picked = sorted(rows, key=key)[:n]
    return "\n\n".join(
        f"<case id='{r['case'].id}' scenario='{r['case'].scenario}'>\nQuestion: {r['case'].question}\n"
        f"Answer: {r['answer']}\nJudge: human={r['judge'].get('human')} spoken={r['judge'].get('spoken')} "
        f"- {r['judge'].get('comment')}\nRules failed: "
        f"{', '.join(c.name for c in r['checks'] if not c.ok) or 'none'}\n</case>"
        for r in picked
    )


async def compare(
    judge: LLMProvider, profile: str, old: dict[str, Any], new: dict[str, Any]
) -> int:
    """+1 if the new answer wins, -1 if the old one does, 0 for a tie (blind, random order)."""
    flip = random.random() < 0.5  # noqa: S311 (order shuffling, not security)
    a, b = (new, old) if flip else (old, new)
    case: Case = old["case"]
    convo = "\n".join(
        f"{'Person' if s == 'microphone' else 'Others'}: {t}" for s, t in case.transcript
    )
    try:
        r = await judge.generate_json(
            instructions=PAIR_JUDGE,
            input_text=(
                f"<profile>\n{profile}\n</profile>\n<conversation>\n{convo}\n</conversation>\n"
                f"<question>{case.question}</question>\n<A>\n{a['answer']}\n</A>\n<B>\n{b['answer']}\n</B>"
            ),
            schema_name="pair_judge",
            schema=PAIR_SCHEMA,
            max_output_tokens=800,
        )
    except LLMError:
        return 0  # a failed comparison counts as a tie
    w = r.data.get("winner")
    if w == "tie":
        return 0
    new_won = (w == "A") == flip
    return 1 if new_won else -1


def rule_failures(rows: list[dict[str, Any]]) -> set[tuple[str, str]]:
    return {(r["case"].id, c.name) for r in rows for c in r["checks"] if not c.ok}


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rounds", type=int, default=2)
    ap.add_argument("--private", action="store_true", help="also use evals/private/cases.json")
    ap.add_argument("--feedback", type=Path)
    args = ap.parse_args()
    settings = Settings()
    if settings.llm_provider == "fake":
        raise SystemExit("Set MEETPILOT_LLM_PROVIDER=anthropic and the API key.")
    llm = make_llm_provider(settings, answers=True)
    fast_judge = make_llm_provider(settings)  # Haiku: per-answer scores
    pair_judge = llm  # Sonnet: the decisive old-vs-new comparison
    profile, cases = load_cases(HERE / "cases.json", None)
    private = HERE / "private" / "cases.json"
    if args.private and private.exists():
        _, extra = load_cases(private, None)
        cases += [c for c in extra if c.id not in {x.id for x in cases}]
    if args.feedback:
        cases += feedback_cases(args.feedback)

    log: list[str] = [f"# Otimização de naturalidade — {datetime.now():%Y-%m-%d %H:%M}", ""]
    current = copilot.STYLE_RULES
    print(f"Base: {len(cases)} casos…", flush=True)
    rows = await answer_all(llm, fast_judge, profile, cases)
    base_avg = sum(score(r["judge"]) for r in rows) / len(rows)
    base_human = sum(int(r["judge"].get("human", 0)) for r in rows) / len(rows)
    log += [f"Linha de base: nota {base_avg:.2f}, humano {base_human:.2f}", ""]
    print(log[-2], flush=True)

    for rnd in range(1, args.rounds + 1):
        print(f"Rodada {rnd}: propondo novas regras…", flush=True)
        proposal = await llm.generate_json(
            instructions=OPTIMIZER,
            input_text=f"<current_rules>\n{current}\n</current_rules>\n<weakest_answers>\n{weakest(rows)}\n</weakest_answers>",
            schema_name="style_rules",
            schema=STYLE_SCHEMA,
            max_output_tokens=4_000,
        )
        candidate = str(proposal.data.get("rules", "")).strip()
        if candidate.count("{tone}") != 1 or len(candidate) < 400:
            log += [f"## Rodada {rnd}: proposta inválida, descartada", ""]
            continue
        copilot.STYLE_RULES = candidate
        new_rows = await answer_all(llm, fast_judge, profile, cases)
        copilot.STYLE_RULES = current
        wins = [
            await compare(pair_judge, profile, o, n) for o, n in zip(rows, new_rows, strict=True)
        ]
        won, lost = wins.count(1), wins.count(-1)
        new_avg = sum(score(r["judge"]) for r in new_rows) / len(new_rows)
        new_human = sum(int(r["judge"].get("human", 0)) for r in new_rows) / len(new_rows)
        broken = rule_failures(new_rows) - rule_failures(rows)
        accepted = won >= lost + 2 and won >= 0.4 * len(cases) and not broken
        log += [
            f"## Rodada {rnd}: {'✅ aceita' if accepted else '❌ rejeitada'}",
            f"Comparação cega: nova venceu {won}, antiga venceu {lost}, empates {wins.count(0)}",
            f"Nota {new_avg:.2f} (antes {sum(score(r['judge']) for r in rows) / len(rows):.2f}) · "
            f"humano {new_human:.2f}",
            f"Regras quebradas que antes passavam: {', '.join(f'{c}:{n}' for c, n in sorted(broken)) or 'nenhuma'}",
            "",
            "**O que mudou:**",
            str(proposal.data.get("changes", "")),
            "",
        ]
        print("\n".join(log[-8:]), flush=True)
        if accepted:
            current, rows = candidate, new_rows

    stamp = f"{datetime.now():%Y%m%d-%H%M}"
    out_dir = HERE / "reports"
    out_dir.mkdir(exist_ok=True)
    (out_dir / f"style-{stamp}.txt").write_text(current + "\n")
    final_avg = sum(score(r["judge"]) for r in rows) / len(rows)
    final_human = sum(int(r["judge"].get("human", 0)) for r in rows) / len(rows)
    log += [
        f"**Resultado:** nota {base_avg:.2f} → {final_avg:.2f} · humano {base_human:.2f} → {final_human:.2f}",
        f"Regras finais: evals/reports/style-{stamp}.txt "
        f"({'mudaram' if current != copilot.STYLE_RULES else 'iguais às atuais'})",
        "",
        "## Respostas finais",
        "",
    ]
    for r in rows:
        log += [
            f"### {r['case'].id} (humano {r['judge'].get('human')})",
            f"**{r['case'].question}**",
            "",
            r["answer"],
            "",
        ]
    (out_dir / f"improve-{stamp}.md").write_text("\n".join(log))
    print(f"\nRelatório: evals/reports/improve-{stamp}.md", flush=True)
    print(json.dumps({"changed": current != copilot.STYLE_RULES}), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
