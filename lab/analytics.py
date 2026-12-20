from collections import Counter
from datetime import timedelta

from django.utils.timezone import now

from .models import Measurement


def latest(s):
    result = {}
    for m in s.entries.all():
        result.setdefault(
            str(m.idx),
            dict(value=m.value, status=m.status, error=m.error, expected=m.expected),
        )
    return result


def stats(lab):
    counts = Counter()
    students = []
    fields = [dict(label=r["label"], outside=0, total=0) for r in lab.readings]
    hints = 0
    for s in lab.sessions.select_related("student").prefetch_related("entries"):
        data = latest(s)
        n = sum(p.get("level", 0) for p in s.progress.values())
        help_events = list(s.help_log or [])
        hints += max(n, len(help_events))
        if s.analysis and s.analysis.get("label"):
            counts[s.analysis["label"]] += 1
        for k, row in data.items():
            item = fields[int(k)]
            item["outside"] += int(row["status"] == "outside")
            item["total"] += 1
        students.append(
            {
                "name": s.student.username,
                "count": len(data),
                "hints": max(n, len(help_events)),
                "help_log": help_events[-20:],
                "submitted_at": s.submitted_at,
                "outside": sum(row["status"] == "outside" for row in data.values()),
            }
        )
    return dict(students=students, fields=fields, faults=counts, hints=hints)


def weekly(labs):
    entries = Measurement.objects.filter(
        session__lab__in=labs, created__gte=now() - timedelta(days=7)
    )
    count = entries.count()
    people = entries.values("session__student").distinct().count()
    return (
        f"Last 7 days · {count} submission{'s' if count != 1 else ''} · "
        f"{entries.filter(status='outside').count()} outside tolerance · "
        f"{people} active student{'s' if people != 1 else ''}"
    )
