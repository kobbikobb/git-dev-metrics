"""Monthly work-category counts for synced repositories."""

from collections import Counter
from pathlib import Path
from typing import TypedDict

from ..cache import open_connection
from ..classification import CATEGORY_BY_SUBCATEGORY
from ..constants import is_bot_login

_MONTHLY_COUNTS = """
WITH coverage AS (
    SELECT lower(repo_org) AS org, lower(repo_name) AS repo,
           printf('%04d-%02d', year, month) AS month, min(partial) AS partial
    FROM synced_months GROUP BY 1, 2, 3
), merges AS (
    SELECT lower(repo_org) AS org, lower(repo_name) AS repo,
           strftime('%Y-%m', merged_at) AS month, number,
           max(nullif(lower(author_login), 'unknown')) AS author
    FROM prs WHERE strftime('%Y-%m', merged_at) BETWEEN ? AND ? GROUP BY 1, 2, 3, 4
)
SELECT s.org || '/' || s.repo AS repository, s.month, s.partial,
       coalesce(c.category, 'unclassified') AS category, c.subcategory,
       m.author, count(m.number) AS n
FROM coverage s LEFT JOIN merges m USING (org, repo, month)
LEFT JOIN pr_classifications c ON c.repo_org = m.org AND c.repo_name = m.repo
    AND c.number = m.number
WHERE s.month BETWEEN ? AND ?
GROUP BY s.org, s.repo, s.month, c.category, c.subcategory, m.author ORDER BY repository, s.month
"""


class MonthMix(TypedDict):
    partial: bool
    counts: Counter[str]
    subcategories: Counter[str]


class RepoMonthMix(MonthMix):
    authors: set[str]


class CombinedMonthMix(MonthMix):
    active_authors: int


def monthly_work_mix(start: str, end: str, db: Path | None) -> dict[str, dict[str, RepoMonthMix]]:
    conn = open_connection(db)
    repos: dict[str, dict[str, RepoMonthMix]] = {
        name: {}
        for (name,) in conn.execute(
            "SELECT DISTINCT lower(repo_org || '/' || repo_name) FROM synced_months"
        )
    }
    rows = conn.execute(_MONTHLY_COUNTS, (start, end, start, end))
    for repo, month, partial, category, subtype, author, count in rows:
        data = repos.setdefault(repo, {}).setdefault(
            month,
            RepoMonthMix(
                partial=bool(partial), counts=Counter(), subcategories=Counter(), authors=set()
            ),
        )
        if not count:
            continue
        if author and not is_bot_login(author):
            data["authors"].add(author)
        if category == "bug_fix":
            category, subtype = "maintenance", "bug_fix"
        data["counts"][category] += count
        if category in ("maintenance", "feature"):
            if CATEGORY_BY_SUBCATEGORY.get(subtype) != category:
                subtype = f"{category}_unspecified"
            data["subcategories"][subtype] += count
    return repos


def combined_work_mix(
    repos: dict[str, dict[str, RepoMonthMix]], months: list[str]
) -> dict[str, CombinedMonthMix]:
    combined = {}
    for month in months:
        rows = [data[month] for data in repos.values() if month in data]
        if rows:
            counts: Counter[str] = Counter()
            subcategories: Counter[str] = Counter()
            for row in rows:
                counts.update(row["counts"])
                subcategories.update(row["subcategories"])
            combined[month] = CombinedMonthMix(
                active_authors=len(set().union(*(row["authors"] for row in rows))),
                partial=len(rows) < len(repos) or any(row["partial"] for row in rows),
                counts=counts,
                subcategories=subcategories,
            )
    return combined
