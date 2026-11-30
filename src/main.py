"""IntentRadar Apify Actor and standalone CLI entrypoint."""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

try:
    from apify import Actor
except ImportError:  # Allows standalone local execution without apify SDK installed.
    Actor = None  # type: ignore[assignment]

HN_BASE = "https://hacker-news.firebaseio.com/v0"
GH_API = "https://api.github.com/search/issues"
DEFAULT_KEYWORDS = ["ai", "automation", "saas", "tool", "script"]

INTENT_RULES: list[tuple[str, re.Pattern[str], int]] = [
    (
        "willing_to_pay",
        re.compile(r"\b(willing to pay|would pay|happy to pay|budget|pricing|paid tool)\b", re.I),
        35,
    ),
    (
        "looking_for_tool",
        re.compile(r"\b(looking for a tool|any tool for|recommend a|recommendation for|need a tool|looking for an? app)\b", re.I),
        25,
    ),
    (
        "alternative_to",
        re.compile(r"\b(alternative to|cheaper than|replacing|migrate from|switched from)\b", re.I),
        22,
    ),
    (
        "pain_point",
        re.compile(r"\b(frustrated with|hate using|pain point|waste of time|tedious|manual work|broken)\b", re.I),
        18,
    ),
    (
        "hire_build",
        re.compile(r"\b(looking for someone to build|freelancer|need a script|need automation|hire a dev)\b", re.I),
        30,
    ),
]


@dataclass
class IntentLead:
    """Normalized buying-intent lead item."""

    id: str
    source: str
    title: str
    url: str
    score: int
    matched_signals: list[str]
    engagement: int
    snippet: str
    created_utc: str


def score_text(title: str, body: str = "", engagement: int = 0) -> tuple[int, list[str]]:
    """Compute a 0-100 buying-intent score and list of matched signal labels."""
    blob = f"{title}\n{body}".strip()
    total = 0
    matched: list[str] = []
    for label, pattern, weight in INTENT_RULES:
        if pattern.search(blob):
            total += weight
            matched.append(label)
    if engagement >= 5:
        total += min(15, engagement // 2)
    return min(100, total), matched


def fetch_json(url: str, timeout: int = 10) -> dict[str, Any] | list[Any]:
    """Fetch and decode JSON from an HTTP endpoint."""
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "IntentRadar-Apify/0.1",
            "Accept": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _passes_filters(score: int, signals: list[str], min_score: int, strict: bool) -> bool:
    if score < min_score:
        return False
    if strict and not signals:
        return False
    return True


def scan_hacker_news(
    keywords: list[str],
    limit: int = 35,
    min_score: int = 15,
    strict: bool = False,
    fetcher: Callable[..., Any] = fetch_json,
) -> list[IntentLead]:
    """Scan Hacker News Ask/Show/New feeds for keyword-matching intent leads."""
    leads: list[IntentLead] = []
    kw_re = re.compile("|".join(re.escape(k) for k in keywords), re.I) if keywords else None
    story_ids: list[int] = []
    for feed in ("askstories", "showstories", "newstories"):
        try:
            ids = fetcher(f"{HN_BASE}/{feed}.json", timeout=10)
            if isinstance(ids, list):
                story_ids.extend(ids[:limit])
        except Exception:
            continue

    for sid in dict.fromkeys(story_ids):
        try:
            item = fetcher(f"{HN_BASE}/item/{sid}.json", timeout=6)
            if not isinstance(item, dict) or item.get("deleted") or item.get("dead"):
                continue
            title = item.get("title", "") or ""
            raw_text = re.sub(r"<[^>]+>", " ", item.get("text", "") or "")
            if kw_re and not kw_re.search(f"{title} {raw_text}"):
                continue
            eng = int(item.get("score", 0) or 0) + int(item.get("descendants", 0) or 0)
            sc, signals = score_text(title, raw_text, eng)
            if not _passes_filters(sc, signals, min_score, strict):
                continue
            ts = datetime.fromtimestamp(item.get("time", 0), tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
            leads.append(
                IntentLead(
                    id=f"hn:{sid}",
                    source="HackerNews",
                    title=title,
                    url=f"https://news.ycombinator.com/item?id={sid}",
                    score=sc,
                    matched_signals=signals,
                    engagement=eng,
                    snippet=raw_text[:220].strip(),
                    created_utc=ts,
                )
            )
        except Exception:
            continue
    return leads


def scan_github_issues(
    keywords: list[str],
    limit: int = 20,
    min_score: int = 15,
    strict: bool = False,
    fetcher: Callable[..., Any] = fetch_json,
) -> list[IntentLead]:
    """Scan open GitHub issues matching keywords for intent signals."""
    leads: list[IntentLead] = []
    q_terms = " OR ".join(keywords[:4]) if keywords else "automation OR tool"
    q = urllib.parse.quote(f"({q_terms}) is:issue is:open")
    url = f"{GH_API}?q={q}&sort=updated&order=desc&per_page={min(limit, 30)}"
    try:
        data = fetcher(url, timeout=12)
        items = data.get("items", []) if isinstance(data, dict) else []
        for it in items:
            title = it.get("title", "") or ""
            body = (it.get("body") or "")[:600]
            eng = int(it.get("comments", 0) or 0)
            sc, signals = score_text(title, body, eng)
            if not _passes_filters(sc, signals, min_score, strict):
                continue
            leads.append(
                IntentLead(
                    id=f"gh:{it.get('id')}",
                    source="GitHub",
                    title=title,
                    url=it.get("html_url", ""),
                    score=sc,
                    matched_signals=signals,
                    engagement=eng,
                    snippet=body[:220].replace("\n", " ").strip(),
                    created_utc=it.get("updated_at", ""),
                )
            )
    except Exception:
        pass
    return leads


def normalize_config(raw: dict[str, Any] | None) -> dict[str, Any]:
    """Normalize Actor or CLI input into validated scanner settings."""
    cfg = raw or {}
    raw_kw = cfg.get("keywords", DEFAULT_KEYWORDS)
    if isinstance(raw_kw, str):
        keywords = [k.strip() for k in raw_kw.split(",") if k.strip()]
    elif isinstance(raw_kw, list):
        keywords = [str(k).strip() for k in raw_kw if str(k).strip()]
    else:
        keywords = list(DEFAULT_KEYWORDS)
    if not keywords:
        keywords = list(DEFAULT_KEYWORDS)

    raw_min = cfg.get("minScore", cfg.get("min_score", 15))
    min_score = max(0, min(100, int(raw_min if raw_min is not None else 15)))

    strict = bool(cfg.get("strict", False))

    raw_max = cfg.get("maxItems", cfg.get("max_items", 50))
    max_items = max(1, min(500, int(raw_max if raw_max is not None else 50)))

    return {
        "keywords": keywords,
        "minScore": min_score,
        "strict": strict,
        "maxItems": max_items,
    }


def run_radar(
    keywords: list[str] | None = None,
    min_score: int = 15,
    strict: bool = False,
    max_items: int = 50,
    hn_limit: int = 35,
    gh_limit: int = 20,
    fetcher: Callable[..., Any] | None = None,
) -> list[dict[str, Any]]:
    """Run all source scanners, sort by score and engagement, and return JSON-serializable dicts."""
    cfg = normalize_config(
        {
            "keywords": keywords if keywords is not None else DEFAULT_KEYWORDS,
            "minScore": min_score,
            "strict": strict,
            "maxItems": max_items,
        }
    )
    active_fetcher = fetcher or fetch_json
    hn = scan_hacker_news(
        cfg["keywords"],
        limit=hn_limit,
        min_score=cfg["minScore"],
        strict=cfg["strict"],
        fetcher=active_fetcher,
    )
    gh = scan_github_issues(
        cfg["keywords"],
        limit=gh_limit,
        min_score=cfg["minScore"],
        strict=cfg["strict"],
        fetcher=active_fetcher,
    )
    ordered = sorted(hn + gh, key=lambda x: (x.score, x.engagement), reverse=True)
    return [asdict(x) for x in ordered[: cfg["maxItems"]]]


async def run_apify_actor() -> int:
    """Execute IntentRadar inside the Apify Actor runtime."""
    if Actor is None:
        raise RuntimeError("apify package is not installed")

    async with Actor:
        raw_input = await Actor.get_input() or {}
        cfg = normalize_config(raw_input)
        Actor.log.info(
            f"IntentRadar scan started: keywords={cfg['keywords']} "
            f"minScore={cfg['minScore']} strict={cfg['strict']} maxItems={cfg['maxItems']}"
        )
        items = await asyncio.to_thread(
            run_radar,
            keywords=cfg["keywords"],
            min_score=cfg["minScore"],
            strict=cfg["strict"],
            max_items=cfg["maxItems"],
        )
        if items:
            await Actor.push_data(items)
        Actor.log.info(f"IntentRadar scan finished: pushed {len(items)} items")
    return 0


def run_standalone(args: argparse.Namespace) -> int:
    """Execute IntentRadar locally without Apify runtime and emit fallback JSON."""
    file_cfg: dict[str, Any] = {}
    if args.input_file:
        input_path = Path(args.input_file)
        file_cfg = json.loads(input_path.read_text(encoding="utf-8"))

    raw_cfg: dict[str, Any] = dict(file_cfg)
    if args.keywords is not None:
        raw_cfg["keywords"] = args.keywords
    if args.min_score is not None:
        raw_cfg["minScore"] = args.min_score
    if args.strict:
        raw_cfg["strict"] = True
    if args.max_items is not None:
        raw_cfg["maxItems"] = args.max_items

    cfg = normalize_config(raw_cfg)
    items = run_radar(
        keywords=cfg["keywords"],
        min_score=cfg["minScore"],
        strict=cfg["strict"],
        max_items=cfg["maxItems"],
    )

    out_path = Path(args.out) if args.out else Path.cwd() / "output" / "leads.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(items, indent=2, ensure_ascii=False)
    out_path.write_text(payload + "\n", encoding="utf-8")

    print(
        f"[IntentRadar standalone] items={len(items)} out={out_path}",
        file=sys.stderr,
    )
    print(payload)
    return 0


def build_parser() -> argparse.ArgumentParser:
    """Build CLI argument parser for standalone runs."""
    parser = argparse.ArgumentParser(description="IntentRadar Apify Actor (dual-mode)")
    parser.add_argument("--keywords", nargs="*", default=None, help="Keywords to match")
    parser.add_argument("--min-score", type=int, default=None, help="Minimum score (0-100)")
    parser.add_argument("--strict", action="store_true", help="Require explicit intent signal match")
    parser.add_argument("--max-items", type=int, default=None, help="Max items to return (1-500)")
    parser.add_argument("--input-file", default=None, help="Optional JSON input file path")
    parser.add_argument("--out", default=None, help="Fallback JSON output file path")
    parser.add_argument("--standalone", action="store_true", help="Force local standalone JSON mode")
    return parser


def main(argv: list[str] | None = None) -> int:
    """Dispatch between Apify Actor runtime and standalone local JSON fallback."""
    parser = build_parser()
    args = parser.parse_args(argv)
    force_standalone = (
        args.standalone
        or args.out is not None
        or args.input_file is not None
        or args.keywords is not None
        or args.min_score is not None
        or args.max_items is not None
        or args.strict
    )
    if Actor is not None and not force_standalone:
        return asyncio.run(run_apify_actor())
    return run_standalone(args)


if __name__ == "__main__":
    raise SystemExit(main())
