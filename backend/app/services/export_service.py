"""行程导出服务（P4 负责）。

生成独立可读的 HTML 行程单与 RFC-5545 格式、带显式时区的 .ics 文件（UC-09）。
导出操作不得写入外部日历。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from html import escape
from typing import Any
from zoneinfo import ZoneInfo

from app.adapters.base import parse_utc

CATEGORY_LABEL = {
    "transport": "Flights", "lodging": "Hotel", "local": "Local transport",
    "meals": "Meals (estimate)", "contingency": "Contingency (estimate)",
}


def _local(utc_text: str, tz: str) -> datetime:
    return parse_utc(utc_text).astimezone(ZoneInfo(tz))


def _money(amount: str | None, currency: str) -> str:
    if amount is None:
        return "Unknown"
    negative = amount.startswith("-")
    whole, _, fraction = amount.lstrip("-").partition(".")
    grouped = f"{int(whole):,}"
    return f"{'−' if negative else ''}{currency} {grouped}{'.' + fraction if fraction else ''}"


def render_html(version: dict[str, Any], trip_title: str) -> str:
    validation = version["validation"]
    budget = validation.get("budget")
    items = sorted(version["items"], key=lambda i: i["start_utc"])
    tz = items[0]["tz"] if items else "UTC"

    live = any(s["mode"] == "LIVE" for s in version["evidence"])
    if live:
        providers = {s["payload"].get("provider") for s in version["evidence"]
                     if s["category"] == "transport" and s.get("payload")}
        name = ", ".join(sorted(p for p in providers if p))
        notice = f"LIVE · {escape(name) + '. ' if name else ''}Fares are quotes. Nothing has been booked."
    else:
        notice = "MOCK · Demo data only — nothing has been booked or charged."
    days: dict[str, list[str]] = {}
    for item in items:
        start, end = _local(item["start_utc"], item["tz"]), _local(item["end_utc"], item["tz"])
        when = start.strftime("%H:%M") if item["start_utc"] == item["end_utc"] else f"{start:%H:%M}–{end:%H:%M}"
        if live:
            when += " " + escape(item["tz"])
        badge = ' <span class="badge">LOCKED</span>' if item["locked"] else ""
        if item.get("source_badge") == "AI_SUGGESTED":
            badge += ' <span class="badge">AI Suggested</span>'
        elif item.get("source_badge") == "ESTIMATED":
            badge += ' <span class="badge">Estimated</span>'
        sources = "".join(f' <span class="tag">{escape(s)}</span>' for s in item.get("evidence_ids", []))
        detail_bits = []
        if item.get("location") and item.get("item_type") in {"activity", "photo_spot"}:
            detail_bits.append(escape(str(item["location"])))
        if item.get("notes"):
            detail_bits.append(escape(str(item["notes"])))
        detail_html = f"<br><small>{' · '.join(detail_bits)}</small>" if detail_bits else ""
        days.setdefault(f"{start:%a, %d %b %Y}", []).append(
            f"<li><strong>{when}</strong> {escape(item['title'])}{badge}{sources}{detail_html}</li>"
        )
    timeline = "".join(f"<h3>{day}</h3><ul>{''.join(rows)}</ul>" for day, rows in days.items()) or "<p>No items.</p>"

    if budget and budget.get("grand_total") is not None:
        currency = budget["base_currency"]
        rows = "".join(
            f"<tr><th>{CATEGORY_LABEL.get(c, escape(c))}</th><td>{_money(v, currency)}</td></tr>"
            for c, v in budget["category_totals"].items()
        )
        budget_html = (
            f"<table>{rows}<tr class='total'><th>Total</th><td>{_money(budget['grand_total'], currency)}</td></tr>"
            + (f"<tr><th>Remaining budget</th><td>{_money(budget['headroom'], currency)}</td></tr>" if budget["headroom"] is not None else "")
            + "</table>"
        )
    else:
        budget_html = "<p><strong>Budget unavailable: missing exchange rate.</strong></p>"

    ideas = "".join(f"<li>{escape(idea['day'])} · {escape(idea['activity'])}</li>" for idea in validation.get("day_ideas", []))
    reasons = "".join(f"<li>{escape(r)}</li>" for r in validation.get("reasons", []))
    assumptions = " ".join(escape(a) for a in validation.get("assumptions", []))
    evidence = "".join(
        f"<tr><th>{escape(e['source_id'])}</th><td>{escape(e['category'])}</td><td>{escape(e['mode'])}</td>"
        f"<td>{_local(e['observed_at'], tz):%d %b %Y %H:%M}</td><td>{_local(e['expires_at'], tz):%d %b %Y %H:%M}</td></tr>"
        for e in version["evidence"]
    )
    title = escape(trip_title)

    return f"""<!DOCTYPE html>
    <html lang="en">
    <head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>{title} · SmartTrip itinerary v{version['version_num']}</title>
    <style>
    body {{ font-family: system-ui, sans-serif; color: #182e35; max-width: 46rem; margin: 2rem auto; padding: 0 1rem; line-height: 1.5; }}
    h1 {{ margin-bottom: .25rem; }} h2 {{ margin-top: 2rem; border-bottom: 1px solid #cddad5; }}
    .status {{ border: 2px solid #086053; border-radius: .75rem; padding: .75rem 1rem; }}
    .badge {{ background: #e3ece9; font-size: .75rem; font-weight: 700; padding: 0 .4rem; border-radius: .25rem; }}
    .tag {{ border: 1px solid #71837e; font-size: .75rem; padding: 0 .3rem; border-radius: .25rem; }}
    .mock {{ background: #fff1c2; color: #5c4300; font-weight: 700; padding: 0 .4rem; border-radius: .25rem; }}
    table {{ border-collapse: collapse; width: 100%; }} th, td {{ text-align: left; padding: .25rem .5rem; border-bottom: 1px solid #e3ece9; }}
    .total {{ font-weight: 700; }} ul {{ padding-left: 1.2rem; }} small {{ color: #4e615b; }}
    </style>
    </head>
    <body>
    <p>{notice}</p>
    <h1>{title}</h1>
    <p>Version {version['version_num']} · {escape(version['state'])}</p>
    <div class="status"><strong>{escape(validation['status'])}</strong>{f'<ul>{reasons}</ul>' if reasons else ''}</div>
    <h2>Timeline</h2>
    {timeline}
    <p><small>{('Times shown in each airport’s local time.' if live else 'Times shown in local time (' + escape(tz) + ').')}</small></p>
    <h2>Budget</h2>
    {budget_html}
    {f'<p><small>Assumptions: {assumptions}</small></p>' if assumptions else ''}
    {f'<h2>Suggested activities · DeepSeek</h2><ul>{ideas}</ul>' if ideas else ''}
    <h2>Sources</h2>
    <table><tr><th>Source</th><th>Type</th><th>Mode</th><th>Observed</th><th>Expires</th></tr>{evidence}</table>
    <p><small>Exported by SmartTrip. Version ID {escape(version['version_id'])}.</small></p>
    </body>
    </html>
    """


def _ics_text(value: str) -> str:
    return value.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def _fold(line: str) -> str:
    raw = line.encode("utf-8")
    if len(raw) <= 75:
        return line
    parts, current = [], b""
    for char in line:
        encoded = char.encode("utf-8")
        if len(current) + len(encoded) > (75 if not parts else 74):
            parts.append(current.decode("utf-8"))
            current = b""
        current += encoded
    parts.append(current.decode("utf-8"))
    return "\r\n ".join(parts)


def _fixed_offset(tz: str, year: int) -> timedelta | None:
    zone = ZoneInfo(tz)
    january = datetime(year, 1, 15, tzinfo=zone).utcoffset()
    july = datetime(year, 7, 15, tzinfo=zone).utcoffset()
    return january if january == july else None


def _offset_text(offset: timedelta) -> str:
    minutes = int(offset.total_seconds() // 60)
    sign = "+" if minutes >= 0 else "-"
    return f"{sign}{abs(minutes) // 60:02d}{abs(minutes) % 60:02d}"


def render_ics(version: dict[str, Any], trip_title: str, now: datetime) -> str:
    items = sorted(version["items"], key=lambda i: i["start_utc"])
    tz = items[0]["tz"] if items else "UTC"
    year = parse_utc(items[0]["start_utc"]).year if items else now.year
    offset = _fixed_offset(tz, year)
    status = "CONFIRMED" if version["state"] == "Accepted" else "TENTATIVE"
    stamp = now.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")

    lines = [
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//SmartTrip//Group 10//EN",
        "CALSCALE:GREGORIAN", "METHOD:PUBLISH",
        f"X-WR-CALNAME:{_ics_text(trip_title)} (SmartTrip v{version['version_num']})",
        f"X-WR-TIMEZONE:{tz}",
    ]
    if offset is not None:
        lines += [
            "BEGIN:VTIMEZONE", f"TZID:{tz}", "BEGIN:STANDARD", "DTSTART:19700101T000000",
            f"TZOFFSETFROM:{_offset_text(offset)}", f"TZOFFSETTO:{_offset_text(offset)}",
            "END:STANDARD", "END:VTIMEZONE",
        ]

    def when(name: str, utc_text: str, item_tz: str) -> str:
        if offset is not None and item_tz == tz:
            return f"{name};TZID={tz}:{_local(utc_text, tz):%Y%m%dT%H%M%S}"
        return f"{name}:{parse_utc(utc_text):%Y%m%dT%H%M%SZ}"

    mode = "LIVE" if any(s["mode"] == "LIVE" for s in version["evidence"]) else "MOCK"
    for item in items:
        summary = item["title"] + (" [LOCKED]" if item["locked"] else "")
        desc_lines = [
            f"Plan status: {version['validation']['status']} (version {version['version_num']}, {version['state']})",
            f"Sources: {', '.join(item['evidence_ids'])} ({mode})" if item.get("evidence_ids") else "Source: your confirmed trip input",
        ]
        if item.get("notes"):
            desc_lines.append(f"Notes: {item['notes']}")
        desc_lines.append("Live fare quote. Nothing has been booked." if mode == "LIVE" else "Demo data only. Nothing has been booked.")
        description = "\n".join(desc_lines)
        lines += ["BEGIN:VEVENT", f"UID:{version['version_id']}-{item['item_id']}@smarttrip.local",
                  f"DTSTAMP:{stamp}", when("DTSTART", item["start_utc"], item["tz"])]
        if item["end_utc"] != item["start_utc"]:
            lines.append(when("DTEND", item["end_utc"], item["tz"]))
        lines += [f"SUMMARY:{_ics_text(summary)}", f"DESCRIPTION:{_ics_text(description)}"]
        if item.get("location"):
            lines.append(f"LOCATION:{_ics_text(str(item['location']))}")
        lines += [f"STATUS:{status}", "TRANSP:OPAQUE", "CATEGORIES:SmartTrip", "END:VEVENT"]
    lines.append("END:VCALENDAR")
    return "\r\n".join(_fold(line) for line in lines) + "\r\n"
