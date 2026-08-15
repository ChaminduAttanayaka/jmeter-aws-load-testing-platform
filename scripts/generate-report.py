#!/usr/bin/env python3

import argparse
import csv
import html
import json
import math
import os
import re
import statistics
from collections import Counter, defaultdict
from datetime import datetime, timezone


def safe_float(value, default=0.0):
    try:
        return float(value)
    except Exception:
        return default


def safe_int(value, default=0):
    try:
        return int(float(value))
    except Exception:
        return default


def percentile(values, pct):
    if not values:
        return 0.0

    ordered = sorted(values)

    if len(ordered) == 1:
        return float(ordered[0])

    rank = (len(ordered) - 1) * (pct / 100.0)
    lower = int(math.floor(rank))
    upper = int(math.ceil(rank))

    if lower == upper:
        return float(ordered[lower])

    fraction = rank - lower

    return (
        ordered[lower] * (1.0 - fraction)
        + ordered[upper] * fraction
    )


def fmt_ms(value):
    value = safe_float(value)

    if value >= 1000:
        return f"{value / 1000.0:.2f}s"

    return f"{value:.0f}ms"


def fmt_num(value):
    try:
        return f"{int(value):,}"
    except Exception:
        return str(value)


def fmt_pct(value):
    return f"{value:.2f}%"


def code_family(code):
    code = str(code or "").strip()

    if len(code) == 3 and code.isdigit():
        first = code[0]

        if first == "2":
            return "2xx"
        if first == "3":
            return "3xx"
        if first == "4":
            return "4xx"
        if first == "5":
            return "5xx"

    return "Transport/Other"


def badge_class(code):
    family = code_family(code)

    return {
        "2xx": "ok",
        "3xx": "info",
        "4xx": "warn",
        "5xx": "bad",
        "Transport/Other": "bad",
    }.get(family, "bad")


def normalize_error_response_body(body):
    """
    Normalize known dynamic values before grouping error response bodies.

    The original response body in error-responses.jsonl is NOT modified.
    This function is used only for report aggregation.

    SOAP/XML values normalized:
      - auditTimestamp
      - messageID

    Namespace prefixes are supported, for example:
      <tec:auditTimestamp>...</tec:auditTimestamp>
      <abc:messageID>...</abc:messageID>

    Responses that differ only in these dynamic values are grouped
    into a single report row with a consolidated count.
    """
    if body is None:
        return ""

    normalized = str(body)

    dynamic_tags = (
        "auditTimestamp",
        "messageID",
    )

    for tag in dynamic_tags:

        pattern = re.compile(
            rf"(<(?:[A-Za-z_][\w.-]*:)?{tag}\b[^>]*>)"
            rf".*?"
            rf"(</(?:[A-Za-z_][\w.-]*:)?{tag}\s*>)",
            flags=re.IGNORECASE | re.DOTALL,
        )

        normalized = pattern.sub(
            rf"\1[DYNAMIC]\2",
            normalized,
        )

    # Formatting-only whitespace between XML elements should not
    # create a different error pattern.
    normalized = re.sub(
        r">\s+<",
        "><",
        normalized,
    )

    return normalized.strip()


def svg_line_chart(points, width=1000, height=260):
    """
    Render two series:
      points = [(x, throughput, error_pct), ...]
    """
    if not points:
        return '<div class="empty">No timeline data available.</div>'

    pad_left = 56
    pad_right = 24
    pad_top = 24
    pad_bottom = 40

    chart_w = width - pad_left - pad_right
    chart_h = height - pad_top - pad_bottom

    max_rps = max((p[1] for p in points), default=1.0) or 1.0

    def x_pos(i):
        if len(points) == 1:
            return pad_left + chart_w / 2

        return pad_left + (
            i / (len(points) - 1)
        ) * chart_w

    def y_rps(value):
        return pad_top + chart_h - (
            value / max_rps
        ) * chart_h

    def y_error(value):
        return pad_top + chart_h - (
            value / 100.0
        ) * chart_h

    rps_path = []
    err_path = []

    for i, (_, rps, err_pct) in enumerate(points):
        command = "M" if i == 0 else "L"

        rps_path.append(
            f"{command}{x_pos(i):.1f},{y_rps(rps):.1f}"
        )

        err_path.append(
            f"{command}{x_pos(i):.1f},{y_error(err_pct):.1f}"
        )

    grid = []

    for step in range(5):
        y = pad_top + (chart_h / 4.0) * step

        grid.append(
            f'<line x1="{pad_left}" y1="{y:.1f}" '
            f'x2="{width - pad_right}" y2="{y:.1f}" '
            'stroke="#253248" stroke-width="1"/>'
        )

    first_label = points[0][0]
    middle_label = points[len(points) // 2][0]
    last_label = points[-1][0]

    return f"""
    <svg viewBox="0 0 {width} {height}"
         role="img"
         aria-label="Throughput and error-rate timeline"
         class="timeline-svg">
        {''.join(grid)}

        <path d="{' '.join(rps_path)}"
              fill="none"
              stroke="#38bdf8"
              stroke-width="3"
              stroke-linejoin="round"
              stroke-linecap="round"/>

        <path d="{' '.join(err_path)}"
              fill="none"
              stroke="#fb7185"
              stroke-width="3"
              stroke-linejoin="round"
              stroke-linecap="round"/>

        <text x="{pad_left}" y="{height - 12}"
              fill="#94a3b8" font-size="12">{html.escape(first_label)}</text>

        <text x="{width / 2}" y="{height - 12}"
              text-anchor="middle"
              fill="#94a3b8" font-size="12">{html.escape(middle_label)}</text>

        <text x="{width - pad_right}" y="{height - 12}"
              text-anchor="end"
              fill="#94a3b8" font-size="12">{html.escape(last_label)}</text>

        <text x="8" y="{pad_top + 12}"
              fill="#38bdf8" font-size="12">
              RPM max {max_rps:.1f}
        </text>

        <text x="8" y="{pad_top + 30}"
              fill="#fb7185" font-size="12">
              Error % scale 0–100
        </text>
    </svg>
    """


def build_observations(
    total,
    pass_count,
    fail_count,
    pass_rate,
    actual_rpm,
    target_rpm,
    p95,
    p99,
    family_counts,
    transport_errors,
):
    observations = []

    if total == 0:
        return [
            (
                "No samples",
                "No JMeter samples were available for analysis.",
                "neutral",
            )
        ]

    if target_rpm > 0:
        delta_pct = (
            (actual_rpm - target_rpm)
            / target_rpm
            * 100.0
        )

        if actual_rpm >= target_rpm * 0.95:
            observations.append(
                (
                    "Throughput target reached",
                    (
                        f"Observed throughput was {actual_rpm:.2f} RPM "
                        f"against a configured target of "
                        f"{target_rpm:.2f} RPM."
                    ),
                    "good",
                )
            )
        else:
            observations.append(
                (
                    "Throughput below target",
                    (
                        f"Observed throughput was {actual_rpm:.2f} RPM, "
                        f"{abs(delta_pct):.1f}% below the configured "
                        f"{target_rpm:.2f} RPM target."
                    ),
                    "warn",
                )
            )

    if family_counts.get("5xx", 0) > 0:
        observations.append(
            (
                "Server-side responses detected",
                (
                    f"{family_counts['5xx']:,} HTTP 5xx responses "
                    "were recorded. Review the affected samplers "
                    "and application-side logs."
                ),
                "bad",
            )
        )

    if family_counts.get("4xx", 0) > 0:
        observations.append(
            (
                "Client/gateway responses detected",
                (
                    f"{family_counts['4xx']:,} HTTP 4xx responses "
                    "were recorded. These may include validation, "
                    "authorization, throttling, or request-policy responses."
                ),
                "warn",
            )
        )

    if transport_errors > 0:
        observations.append(
            (
                "Transport errors detected",
                (
                    f"{transport_errors:,} samples were non-HTTP "
                    "transport/TLS/connectivity failures."
                ),
                "bad",
            )
        )

    if fail_count == 0:
        observations.append(
            (
                "No failed samples",
                "All recorded samples were successful according to JMeter.",
                "good",
            )
        )
    elif pass_count == 0:
        observations.append(
            (
                "No successful samples",
                "Every recorded sample was marked unsuccessful.",
                "bad",
            )
        )
    else:
        observations.append(
            (
                "Mixed result set",
                (
                    f"Pass rate was {pass_rate:.2f}% "
                    f"({pass_count:,} passed / {fail_count:,} failed)."
                ),
                "neutral",
            )
        )

    observations.append(
        (
            "Tail latency",
            (
                f"Overall p95 response time was {fmt_ms(p95)} "
                f"and p99 was {fmt_ms(p99)}."
            ),
            "neutral",
        )
    )

    return observations[:6]


def main():
    parser = argparse.ArgumentParser()

    parser.add_argument("--result", required=True)
    parser.add_argument("--report-dir", required=True)

    parser.add_argument("--threads", default="0")
    parser.add_argument("--ramp-up", default="0")
    parser.add_argument("--duration", default="0")
    parser.add_argument("--throughput-rpm", default="0")

    args = parser.parse_args()

    result_file = args.result
    report_dir = args.report_dir

    os.makedirs(report_dir, exist_ok=True)

    error_response_file = os.path.join(
        os.path.dirname(result_file),
        "error-responses.jsonl",
    )

    error_body_counts = Counter()

    if os.path.isfile(error_response_file):

        with open(
            error_response_file,
            "r",
            encoding="utf-8",
            errors="replace",
        ) as error_handle:

            for line in error_handle:

                line = line.strip()

                if not line:
                    continue

                try:
                    event = json.loads(line)
                except Exception:
                    continue

                response_code = str(
                    event.get("responseCode", "")
                )

                # Keep 429 in JMeter totals/response-code analytics,
                # but intentionally exclude its body from this report.
                if response_code == "429":
                    continue

                raw_response_body = str(
                    event.get(
                        "responseBody",
                        "",
                    )
                )

                normalized_response_body = (
                    normalize_error_response_body(
                        raw_response_body
                    )
                )

                successful = bool(event.get("successful", False))

                key = (
                    str(event.get("sampler", "")),
                    response_code,
                    str(event.get("responseMessage", "")),
                    normalized_response_body,
                    successful,
                )

                error_body_counts[key] += 1

    rows = []

    with open(
        result_file,
        "r",
        encoding="utf-8-sig",
        errors="replace",
        newline="",
    ) as handle:

        reader = csv.DictReader(handle)

        if not reader.fieldnames:
            raise SystemExit(
                "result.jtl has no CSV header."
            )

        for row in reader:
            rows.append(row)

    total = len(rows)

    passed = 0
    failed = 0

    elapsed_values = []
    latency_values = []
    connect_values = []

    total_received = 0
    total_sent = 0

    timestamps = []
    sample_end_timestamps = []

    family_counts = Counter()
    code_counts = defaultdict(Counter)

    sampler_stats = defaultdict(
        lambda: {
            "total": 0,
            "pass": 0,
            "fail": 0,
            "elapsed": [],
            "latency": [],
            "connect": [],
            "received": 0,
            "sent": 0,
            "codes": Counter(),
        }
    )

    for row in rows:

        success = (
            str(row.get("success", ""))
            .strip()
            .lower()
            == "true"
        )

        if success:
            passed += 1
        else:
            failed += 1

        label = (
            str(row.get("label", "")).strip()
            or "(unnamed sampler)"
        )

        code = (
            str(row.get("responseCode", "")).strip()
            or "(empty)"
        )

        message = (
            str(row.get("responseMessage", "")).strip()
            or "(empty)"
        )

        elapsed = safe_float(
            row.get("elapsed", 0)
        )

        latency = safe_float(
            row.get("Latency", row.get("latency", 0))
        )

        connect = safe_float(
            row.get(
                "Connect",
                row.get("connect", row.get("Connect Time", 0)),
            )
        )

        received = safe_int(
            row.get("bytes", 0)
        )

        sent = safe_int(
            row.get("sentBytes", 0)
        )

        timestamp = safe_float(
            row.get("timeStamp", 0)
        )

        elapsed_values.append(elapsed)
        latency_values.append(latency)

        if connect >= 0:
            connect_values.append(connect)

        total_received += max(received, 0)
        total_sent += max(sent, 0)

        if timestamp > 0:
            timestamps.append(timestamp)
            sample_end_timestamps.append(
                timestamp + elapsed
            )

        family = code_family(code)

        family_counts[family] += 1

        status = "PASS" if success else "FAIL"

        code_counts[
            (code, message)
        ][status] += 1

        stat = sampler_stats[label]

        stat["total"] += 1

        if success:
            stat["pass"] += 1
        else:
            stat["fail"] += 1

        stat["elapsed"].append(elapsed)
        stat["latency"].append(latency)
        stat["connect"].append(connect)
        stat["received"] += max(received, 0)
        stat["sent"] += max(sent, 0)
        stat["codes"][code] += 1

    pass_rate = (
        passed / total * 100.0
        if total
        else 0.0
    )

    error_rate = (
        failed / total * 100.0
        if total
        else 0.0
    )

    configured_duration = safe_float(
        args.duration
    )

    if timestamps and sample_end_timestamps:
        actual_duration_sec = max(
            (
                max(sample_end_timestamps)
                - min(timestamps)
            )
            / 1000.0,
            0.001,
        )
    else:
        actual_duration_sec = max(
            configured_duration,
            0.001,
        )

    actual_rpm = (
        (total / actual_duration_sec) * 60.0
        if actual_duration_sec > 0
        else 0.0
    )

    target_rpm = safe_float(
        args.throughput_rpm
    )

    avg_elapsed = (
        statistics.mean(elapsed_values)
        if elapsed_values
        else 0.0
    )

    median_elapsed = percentile(
        elapsed_values,
        50,
    )

    p90 = percentile(elapsed_values, 90)
    p95 = percentile(elapsed_values, 95)
    p99 = percentile(elapsed_values, 99)

    min_elapsed = (
        min(elapsed_values)
        if elapsed_values
        else 0.0
    )

    max_elapsed = (
        max(elapsed_values)
        if elapsed_values
        else 0.0
    )

    avg_latency = (
        statistics.mean(latency_values)
        if latency_values
        else 0.0
    )

    avg_connect = (
        statistics.mean(connect_values)
        if connect_values
        else 0.0
    )

    transport_errors = (
        family_counts.get(
            "Transport/Other",
            0,
        )
    )

    # --------------------------------------------------------
    # Timeline aggregation
    # --------------------------------------------------------

    timeline = []

    if timestamps:
        start_ts = min(timestamps)

        # Keep report readable for both short and long runs.
        if actual_duration_sec <= 120:
            bucket_sec = 5
        elif actual_duration_sec <= 900:
            bucket_sec = 15
        else:
            bucket_sec = 30

        buckets = defaultdict(
            lambda: {
                "total": 0,
                "fail": 0,
                "elapsed": [],
            }
        )

        for row in rows:
            timestamp = safe_float(
                row.get("timeStamp", 0)
            )

            if timestamp <= 0:
                continue

            offset_sec = (
                timestamp - start_ts
            ) / 1000.0

            bucket_index = int(
                offset_sec // bucket_sec
            )

            bucket = buckets[bucket_index]

            bucket["total"] += 1

            success = (
                str(row.get("success", ""))
                .strip()
                .lower()
                == "true"
            )

            if not success:
                bucket["fail"] += 1

            bucket["elapsed"].append(
                safe_float(
                    row.get("elapsed", 0)
                )
            )

        for bucket_index in sorted(buckets):
            bucket = buckets[bucket_index]

            rps = (
                bucket["total"]
                / bucket_sec
            )

            bucket_error_pct = (
                bucket["fail"]
                / bucket["total"]
                * 100.0
                if bucket["total"]
                else 0.0
            )

            timeline.append(
                (
                    f"+{bucket_index * bucket_sec}s",
                    rps,
                    bucket_error_pct,
                )
            )

    # --------------------------------------------------------
    # Per-sampler summaries
    # --------------------------------------------------------

    sampler_rows = []

    for label, stat in sampler_stats.items():

        total_count = stat["total"]
        pass_count = stat["pass"]
        fail_count = stat["fail"]

        pass_pct = (
            pass_count
            / total_count
            * 100.0
            if total_count
            else 0.0
        )

        elapsed = stat["elapsed"]

        dominant_code = ""

        if stat["codes"]:
            dominant_code = (
                stat["codes"]
                .most_common(1)[0][0]
            )

        sampler_rows.append(
            {
                "label": label,
                "total": total_count,
                "pass": pass_count,
                "fail": fail_count,
                "passPct": pass_pct,
                "avg": (
                    statistics.mean(elapsed)
                    if elapsed
                    else 0.0
                ),
                "p50": percentile(elapsed, 50),
                "p90": percentile(elapsed, 90),
                "p95": percentile(elapsed, 95),
                "p99": percentile(elapsed, 99),
                "min": (
                    min(elapsed)
                    if elapsed
                    else 0.0
                ),
                "max": (
                    max(elapsed)
                    if elapsed
                    else 0.0
                ),
                "dominantCode": dominant_code,
                "received": stat["received"],
                "sent": stat["sent"],
            }
        )

    sampler_rows.sort(
        key=lambda row: row["label"]
    )

    # --------------------------------------------------------
    # Display policy: hide HTTP 429 ONLY from the
    # Sampler Performance Matrix / sampler_rows output.
    #
    # 429 remains untouched in:
    #   - raw JTL
    #   - overall totals and failed counts
    #   - response-code distribution/breakdown
    #   - pass/fail summary
    #   - other error analytics
    #
    # A sampler is hidden here only when its dominant response
    # code is HTTP 429.
    # --------------------------------------------------------
    sampler_rows = [
        row
        for row in sampler_rows
        if str(row.get("dominantCode", "")).strip() != "429"
    ]

    top_failures = sorted(
        sampler_rows,
        key=lambda row: (
            -row["fail"],
            -row["p95"],
        ),
    )[:8]

    slowest = sorted(
        sampler_rows,
        key=lambda row: (
            -row["p95"],
            -row["p99"],
        ),
    )[:8]

    # --------------------------------------------------------
    # Smart observations
    # --------------------------------------------------------

    observations = build_observations(
        total=total,
        pass_count=passed,
        fail_count=failed,
        pass_rate=pass_rate,
        actual_rpm=actual_rpm,
        target_rpm=target_rpm,
        p95=p95,
        p99=p99,
        family_counts=family_counts,
        transport_errors=transport_errors,
    )

    # --------------------------------------------------------
    # Response-code family bars
    # --------------------------------------------------------

    family_order = [
        "2xx",
        "3xx",
        "4xx",
        "5xx",
        "Transport/Other",
    ]

    family_html = []

    for family in family_order:
        count = family_counts.get(
            family,
            0,
        )

        pct_value = (
            count / total * 100.0
            if total
            else 0.0
        )

        family_class = {
            "2xx": "bar-good",
            "3xx": "bar-info",
            "4xx": "bar-warn",
            "5xx": "bar-bad",
            "Transport/Other": "bar-bad",
        }[family]

        family_html.append(
            f"""
            <div class="family-row">
                <div class="family-name">{html.escape(family)}</div>

                <div class="bar-track">
                    <div class="bar-fill {family_class}"
                         style="width:{pct_value:.4f}%"></div>
                </div>

                <div class="family-value">
                    {count:,}
                    <span>{pct_value:.2f}%</span>
                </div>
            </div>
            """
        )

    # --------------------------------------------------------
    # Observation cards
    # --------------------------------------------------------

    observation_html = []

    for title, description, tone in observations:
        observation_html.append(
            f"""
            <article class="observation {tone}">
                <div class="observation-dot"></div>
                <div>
                    <h3>{html.escape(title)}</h3>
                    <p>{html.escape(description)}</p>
                </div>
            </article>
            """
        )

    # --------------------------------------------------------
    # Sampler table
    # --------------------------------------------------------

    sampler_table_rows = []

    for row in sampler_rows:
        sampler_table_rows.append(
            f"""
            <tr>
                <td class="sampler-name">
                    {html.escape(row['label'])}
                </td>

                <td>
                    <span class="code-pill {badge_class(row['dominantCode'])}">
                        {html.escape(row['dominantCode'] or '-')}
                    </span>
                </td>

                <td>{row['total']:,}</td>

                <td class="good-text">
                    {row['pass']:,}
                </td>

                <td class="bad-text">
                    {row['fail']:,}
                </td>

                <td>{row['passPct']:.2f}%</td>

                <td>{fmt_ms(row['avg'])}</td>
                <td>{fmt_ms(row['p50'])}</td>
                <td>{fmt_ms(row['p90'])}</td>
                <td>{fmt_ms(row['p95'])}</td>
                <td>{fmt_ms(row['p99'])}</td>
                <td>{fmt_ms(row['max'])}</td>
            </tr>
            """
        )

    # --------------------------------------------------------
    # Top failures / slowest
    # --------------------------------------------------------

    def mini_table(
        rows_to_render,
        mode,
    ):
        rendered = []

        for row in rows_to_render:
            if mode == "failure":
                metric = f"{row['fail']:,} failures"
                second = f"{row['passPct']:.2f}% pass"
            else:
                metric = f"p95 {fmt_ms(row['p95'])}"
                second = f"p99 {fmt_ms(row['p99'])}"

            rendered.append(
                f"""
                <div class="rank-row">
                    <div class="rank-name">
                        {html.escape(row['label'])}
                    </div>

                    <div class="rank-values">
                        <strong>{html.escape(metric)}</strong>
                        <span>{html.escape(second)}</span>
                    </div>
                </div>
                """
            )

        return "".join(rendered) or (
            '<div class="empty">No data available.</div>'
        )

    # --------------------------------------------------------
    # Response-code table
    # --------------------------------------------------------

    response_rows = []

    for (code, message), counts in sorted(
        code_counts.items(),
        key=lambda item: (
            -(
                item[1]["PASS"]
                + item[1]["FAIL"]
            ),
            item[0][0],
        ),
    ):

        count = (
            counts["PASS"]
            + counts["FAIL"]
        )

        response_rows.append(
            f"""
            <tr>
                <td>
                    <span class="code-pill {badge_class(code)}">
                        {html.escape(code)}
                    </span>
                </td>

                <td>{html.escape(message)}</td>
                <td>{count:,}</td>

                <td class="good-text">
                    {counts['PASS']:,}
                </td>

                <td class="bad-text">
                    {counts['FAIL']:,}
                </td>

                <td>
                    {
                        (
                            counts['PASS']
                            / count
                            * 100.0
                        )
                        if count
                        else 0.0
                    :.2f}%
                </td>
            </tr>
            """
        )


    # --------------------------------------------------------
    # Passed & failed response body analysis
    # --------------------------------------------------------

    error_body_rows = []

    for (
        sampler,
        code,
        message,
        body,
        successful,
    ), count in sorted(
        error_body_counts.items(),
        key=lambda item: (
            -item[1],
            item[0][0],
            item[0][1],
        ),
    )[:100]:

        display_body = body or "(empty response body)"

        error_body_rows.append(
            f"""
            <tr>
                <td class="sampler-name">
                    {html.escape(sampler or '(unnamed sampler)')}
                </td>

                <td>
                    <span class="code-pill {badge_class(code)}">
                        {html.escape(code or '-')}
                    </span>
                </td>

                <td>{"PASSED" if successful else "FAILED"}</td>
                <td>{html.escape(message or '-')}</td>
                <td>{count:,}</td>

                <td>
                    <pre class="response-body">{html.escape(display_body)}</pre>
                </td>
            </tr>
            """
        )

    error_body_table_html = (
        "".join(error_body_rows)
        if error_body_rows
        else """
            <tr>
                <td colspan="6" class="empty">
                    No response bodies were captured.
                </td>
            </tr>
        """
    )

    # --------------------------------------------------------
    # Final HTML
    # --------------------------------------------------------

    generated_at = datetime.now(
        timezone.utc
    ).strftime("%Y-%m-%d %H:%M:%S UTC")

    achieved_target_pct = (
        actual_rpm
        / target_rpm
        * 100.0
        if target_rpm > 0
        else 0.0
    )

    throughput_target_text = (
        f"{target_rpm:g} RPM"
        if target_rpm > 0
        else "Unlimited"
    )

    throughput_target_sub = (
        f"{achieved_target_pct:.1f}% of target"
        if target_rpm > 0
        else "No limiter configured"
    )

    report_html = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>JMeter Load Test - Detailed Analysis</title>

<style>
:root {{
    --bg: #07111f;
    --surface: #0d1828;
    --surface-2: #101f32;
    --surface-3: #13263d;
    --border: #24364f;

    --text: #ecf3fb;
    --muted: #92a4b8;

    --good: #34d399;
    --good-soft: rgba(52,211,153,.13);

    --bad: #fb7185;
    --bad-soft: rgba(251,113,133,.12);

    --warn: #fbbf24;
    --warn-soft: rgba(251,191,36,.12);

    --info: #38bdf8;
    --info-soft: rgba(56,189,248,.12);

    --violet: #a78bfa;

    --shadow:
        0 22px 70px rgba(0,0,0,.24);
}}

* {{
    box-sizing: border-box;
}}

html {{
    scroll-behavior: smooth;
}}

body {{
    margin: 0;
    background:
        radial-gradient(
            circle at 92% 3%,
            rgba(56,189,248,.14),
            transparent 25%
        ),
        radial-gradient(
            circle at 8% 10%,
            rgba(167,139,250,.10),
            transparent 24%
        ),
        var(--bg);
    color: var(--text);
    font-family:
        Inter,
        ui-sans-serif,
        system-ui,
        -apple-system,
        BlinkMacSystemFont,
        "Segoe UI",
        sans-serif;
}}

a {{
    color: inherit;
}}

.page {{
    width: min(1560px, 95vw);
    margin: 0 auto;
    padding: 32px 0 70px;
}}

.hero {{
    position: relative;
    overflow: hidden;
    padding: 32px;
    border: 1px solid var(--border);
    border-radius: 22px;
    background:
        linear-gradient(
            135deg,
            rgba(56,189,248,.13),
            rgba(167,139,250,.08) 48%,
            rgba(52,211,153,.06)
        ),
        rgba(13,24,40,.9);
    box-shadow: var(--shadow);
}}

.hero::after {{
    content: "";
    position: absolute;
    width: 300px;
    height: 300px;
    border-radius: 50%;
    right: -120px;
    top: -170px;
    background:
        radial-gradient(
            circle,
            rgba(56,189,248,.18),
            transparent 67%
        );
}}

.eyebrow {{
    margin: 0 0 8px;
    color: var(--info);
    font-weight: 800;
    letter-spacing: .11em;
    text-transform: uppercase;
    font-size: 12px;
}}

.hero h1 {{
    margin: 0;
    font-size: clamp(30px, 5vw, 52px);
    line-height: 1.05;
    letter-spacing: -.025em;
}}

.hero-sub {{
    margin: 12px 0 0;
    color: var(--muted);
    max-width: 920px;
    line-height: 1.65;
}}

.hero-meta {{
    display: flex;
    flex-wrap: wrap;
    gap: 10px;
    margin-top: 22px;
}}

.chip {{
    border: 1px solid var(--border);
    background: rgba(7,17,31,.45);
    border-radius: 999px;
    padding: 8px 12px;
    color: #c9d6e4;
    font-size: 13px;
}}

.section {{
    margin-top: 22px;
}}

.section-title-row {{
    display: flex;
    justify-content: space-between;
    align-items: end;
    gap: 20px;
    margin-bottom: 12px;
}}

.section-title-row h2 {{
    margin: 0;
    font-size: 22px;
}}

.section-title-row p {{
    margin: 0;
    color: var(--muted);
    font-size: 13px;
}}

.grid {{
    display: grid;
    gap: 14px;
}}

.config-grid {{
    grid-template-columns: repeat(4, minmax(0, 1fr));
}}

.kpi-grid {{
    grid-template-columns: repeat(4, minmax(0, 1fr));
}}

.latency-grid {{
    grid-template-columns: repeat(6, minmax(0, 1fr));
}}

.two-col {{
    grid-template-columns:
        minmax(0, 1.25fr)
        minmax(320px, .75fr);
}}

.card {{
    border: 1px solid var(--border);
    background: rgba(13,24,40,.88);
    border-radius: 17px;
    padding: 18px;
    box-shadow: 0 12px 35px rgba(0,0,0,.14);
}}

.card-label {{
    color: var(--muted);
    text-transform: uppercase;
    letter-spacing: .075em;
    font-size: 11px;
    font-weight: 800;
}}

.card-value {{
    margin-top: 8px;
    font-size: 28px;
    font-weight: 850;
    line-height: 1.05;
}}

.card-sub {{
    margin-top: 6px;
    color: var(--muted);
    font-size: 12px;
}}

.good-text {{
    color: var(--good);
    font-weight: 800;
}}

.bad-text {{
    color: var(--bad);
    font-weight: 800;
}}

.warn-text {{
    color: var(--warn);
}}

.info-text {{
    color: var(--info);
}}

.panel {{
    border: 1px solid var(--border);
    background: rgba(13,24,40,.88);
    border-radius: 18px;
    padding: 20px;
    box-shadow: 0 15px 40px rgba(0,0,0,.14);
}}

.panel h3 {{
    margin: 0 0 14px;
    font-size: 18px;
}}

.progress {{
    display: flex;
    overflow: hidden;
    height: 14px;
    border-radius: 999px;
    background: #1b2b40;
}}

.progress-pass {{
    background:
        linear-gradient(
            90deg,
            #10b981,
            #34d399
        );
}}

.progress-fail {{
    background:
        linear-gradient(
            90deg,
            #f43f5e,
            #fb7185
        );
}}

.progress-caption {{
    display: flex;
    justify-content: space-between;
    gap: 16px;
    margin-top: 10px;
    font-size: 13px;
    color: var(--muted);
}}

.family-row {{
    display: grid;
    grid-template-columns: 115px 1fr 110px;
    gap: 12px;
    align-items: center;
    margin: 14px 0;
}}

.family-name {{
    font-weight: 750;
}}

.family-value {{
    text-align: right;
    font-weight: 800;
}}

.family-value span {{
    display: block;
    font-weight: 500;
    color: var(--muted);
    font-size: 11px;
}}

.bar-track {{
    height: 10px;
    background: #1a2a3e;
    border-radius: 999px;
    overflow: hidden;
}}

.bar-fill {{
    height: 100%;
    border-radius: 999px;
}}

.bar-good {{
    background: var(--good);
}}

.bar-info {{
    background: var(--info);
}}

.bar-warn {{
    background: var(--warn);
}}

.bar-bad {{
    background: var(--bad);
}}

.observations {{
    display: grid;
    gap: 10px;
}}

.observation {{
    display: grid;
    grid-template-columns: 12px 1fr;
    gap: 12px;
    padding: 14px;
    border: 1px solid var(--border);
    border-radius: 13px;
    background: rgba(16,31,50,.72);
}}

.observation-dot {{
    width: 10px;
    height: 10px;
    margin-top: 5px;
    border-radius: 50%;
    background: var(--muted);
}}

.observation.good .observation-dot {{
    background: var(--good);
}}

.observation.warn .observation-dot {{
    background: var(--warn);
}}

.observation.bad .observation-dot {{
    background: var(--bad);
}}

.observation h3 {{
    margin: 0 0 4px;
    font-size: 14px;
}}

.observation p {{
    margin: 0;
    color: var(--muted);
    font-size: 13px;
    line-height: 1.5;
}}

.timeline-svg {{
    width: 100%;
    height: auto;
    display: block;
}}

.legend {{
    display: flex;
    gap: 16px;
    flex-wrap: wrap;
    margin-top: 8px;
    color: var(--muted);
    font-size: 12px;
}}

.legend-item {{
    display: flex;
    align-items: center;
    gap: 7px;
}}

.legend-dot {{
    width: 9px;
    height: 9px;
    border-radius: 50%;
}}

.rank-list {{
    display: grid;
    gap: 8px;
}}

.rank-row {{
    display: grid;
    grid-template-columns: minmax(0,1fr) auto;
    gap: 14px;
    padding: 12px 0;
    border-bottom: 1px solid rgba(36,54,79,.68);
}}

.rank-row:last-child {{
    border-bottom: 0;
}}

.rank-name {{
    overflow-wrap: anywhere;
    line-height: 1.42;
}}

.rank-values {{
    text-align: right;
    min-width: 110px;
}}

.rank-values strong {{
    display: block;
}}

.rank-values span {{
    color: var(--muted);
    font-size: 11px;
}}

.table-wrap {{
    overflow-x: auto;
    border: 1px solid var(--border);
    border-radius: 14px;
}}

table {{
    width: 100%;
    border-collapse: collapse;
    min-width: 1150px;
}}

thead th {{
    position: sticky;
    top: 0;
    z-index: 1;
    padding: 11px 12px;
    background: #14253a;
    border-bottom: 1px solid var(--border);
    color: #b8c7d8;
    text-align: left;
    font-size: 10px;
    text-transform: uppercase;
    letter-spacing: .06em;
    white-space: nowrap;
}}

tbody td {{
    padding: 11px 12px;
    border-bottom: 1px solid rgba(36,54,79,.62);
    font-size: 13px;
    vertical-align: top;
}}

tbody tr:hover {{
    background: rgba(56,189,248,.035);
}}

.sampler-name {{
    max-width: 520px;
    min-width: 300px;
    overflow-wrap: anywhere;
    font-weight: 620;
}}

.response-body {{
    margin: 0;
    max-width: 760px;
    max-height: 260px;
    overflow: auto;
    white-space: pre-wrap;
    word-break: break-word;
    padding: 10px;
    border-radius: 9px;
    background: #07111f;
    border: 1px solid #24364f;
    color: #d7e3f0;
    font-size: 11px;
    line-height: 1.45;
}}

.code-pill {{
    display: inline-flex;
    min-width: 54px;
    justify-content: center;
    padding: 4px 8px;
    border-radius: 999px;
    border: 1px solid var(--border);
    font-size: 11px;
    font-weight: 850;
}}

.code-pill.ok {{
    color: #a7f3d0;
    background: var(--good-soft);
    border-color: rgba(52,211,153,.28);
}}

.code-pill.info {{
    color: #bae6fd;
    background: var(--info-soft);
    border-color: rgba(56,189,248,.28);
}}

.code-pill.warn {{
    color: #fde68a;
    background: var(--warn-soft);
    border-color: rgba(251,191,36,.28);
}}

.code-pill.bad {{
    color: #fecdd3;
    background: var(--bad-soft);
    border-color: rgba(251,113,133,.28);
}}

.note {{
    color: var(--muted);
    font-size: 12px;
    line-height: 1.58;
}}

.report-links {{
    display: flex;
    flex-wrap: wrap;
    gap: 10px;
}}

.report-link {{
    display: inline-flex;
    padding: 9px 12px;
    border: 1px solid var(--border);
    border-radius: 10px;
    text-decoration: none;
    background: rgba(16,31,50,.75);
    font-size: 12px;
    font-weight: 750;
}}

.report-link:hover {{
    border-color: var(--info);
}}

.empty {{
    color: var(--muted);
    padding: 12px 0;
}}

.footer {{
    margin-top: 30px;
    padding: 20px 0;
    color: var(--muted);
    font-size: 11px;
    text-align: center;
}}

@media (max-width: 1180px) {{
    .config-grid,
    .kpi-grid {{
        grid-template-columns:
            repeat(2, minmax(0,1fr));
    }}

    .latency-grid {{
        grid-template-columns:
            repeat(3, minmax(0,1fr));
    }}

    .two-col {{
        grid-template-columns: 1fr;
    }}
}}

@media (max-width: 640px) {{
    .page {{
        width: 96vw;
    }}

    .hero {{
        padding: 22px;
    }}

    .config-grid,
    .kpi-grid,
    .latency-grid {{
        grid-template-columns: 1fr;
    }}

    .family-row {{
        grid-template-columns: 72px 1fr 72px;
    }}
}}
</style>
</head>

<body>
<main class="page">

<section class="hero">
    <p class="eyebrow">Performance Engineering</p>

    <h1>JMeter Load Test — Detailed Analysis</h1>

    <p class="hero-sub">
        Smart execution summary generated directly from JMeter result.jtl.
        PASS/FAIL is response-based: JMeter's recorded success value is used
        and does not control Jenkins pipeline success.
    </p>

    <div class="hero-meta">
        <span class="chip">
            Generated {html.escape(generated_at)}
        </span>

        <span class="chip">
            Actual test window {actual_duration_sec:.1f}s
        </span>

        <span class="chip">
            {len(sampler_rows)} samplers analyzed
        </span>
    </div>
</section>


<section class="section">
    <div class="section-title-row">
        <h2>Test Configuration</h2>
        <p>Runtime parameters supplied by Jenkins.</p>
    </div>

    <div class="grid config-grid">

        <div class="card">
            <div class="card-label">Threads</div>
            <div class="card-value info-text">
                {html.escape(str(args.threads))}
            </div>
            <div class="card-sub">
                Concurrent virtual users
            </div>
        </div>

        <div class="card">
            <div class="card-label">Ramp Up</div>
            <div class="card-value">
                {html.escape(str(args.ramp_up))}s
            </div>
            <div class="card-sub">
                Thread startup period
            </div>
        </div>

        <div class="card">
            <div class="card-label">Duration</div>
            <div class="card-value">
                {html.escape(str(args.duration))}s
            </div>
            <div class="card-sub">
                Configured load-test duration
            </div>
        </div>

        <div class="card">
            <div class="card-label">Throughput Target</div>
            <div class="card-value">
                {html.escape(throughput_target_text)}
            </div>
            <div class="card-sub">
                {html.escape(throughput_target_sub)}
            </div>
        </div>

    </div>
</section>


<section class="section">
    <div class="section-title-row">
        <h2>Executive Summary</h2>
        <p>Core outcome and throughput indicators.</p>
    </div>

    <div class="grid kpi-grid">

        <div class="card">
            <div class="card-label">Total Samples</div>
            <div class="card-value">
                {total:,}
            </div>
            <div class="card-sub">
                All recorded requests
            </div>
        </div>

        <div class="card">
            <div class="card-label">Passed</div>
            <div class="card-value good-text">
                {passed:,}
            </div>
            <div class="card-sub">
                {pass_rate:.2f}% pass rate
            </div>
        </div>

        <div class="card">
            <div class="card-label">Failed</div>
            <div class="card-value bad-text">
                {failed:,}
            </div>
            <div class="card-sub">
                {error_rate:.2f}% error rate
            </div>
        </div>

        <div class="card">
            <div class="card-label">Observed Throughput</div>
            <div class="card-value info-text">
                {actual_rpm:.2f}
            </div>
            <div class="card-sub">
                requests / minute
            </div>
        </div>

    </div>

    <div class="panel" style="margin-top:14px;">
        <h3>Success vs Failure</h3>

        <div class="progress">
            <div class="progress-pass"
                 style="width:{pass_rate:.4f}%"></div>

            <div class="progress-fail"
                 style="width:{error_rate:.4f}%"></div>
        </div>

        <div class="progress-caption">
            <span>
                Passed {passed:,} ({pass_rate:.2f}%)
            </span>

            <span>
                Failed {failed:,} ({error_rate:.2f}%)
            </span>
        </div>
    </div>
</section>


<section class="section">
    <div class="section-title-row">
        <h2>Latency & Timing</h2>
        <p>Overall distribution across every sample.</p>
    </div>

    <div class="grid latency-grid">

        <div class="card">
            <div class="card-label">Average</div>
            <div class="card-value">
                {fmt_ms(avg_elapsed)}
            </div>
        </div>

        <div class="card">
            <div class="card-label">Median / p50</div>
            <div class="card-value">
                {fmt_ms(median_elapsed)}
            </div>
        </div>

        <div class="card">
            <div class="card-label">p90</div>
            <div class="card-value">
                {fmt_ms(p90)}
            </div>
        </div>

        <div class="card">
            <div class="card-label">p95</div>
            <div class="card-value warn-text">
                {fmt_ms(p95)}
            </div>
        </div>

        <div class="card">
            <div class="card-label">p99</div>
            <div class="card-value bad-text">
                {fmt_ms(p99)}
            </div>
        </div>

        <div class="card">
            <div class="card-label">Maximum</div>
            <div class="card-value">
                {fmt_ms(max_elapsed)}
            </div>
        </div>

    </div>

    <div class="grid kpi-grid" style="margin-top:14px;">

        <div class="card">
            <div class="card-label">Minimum</div>
            <div class="card-value">
                {fmt_ms(min_elapsed)}
            </div>
        </div>

        <div class="card">
            <div class="card-label">Avg Latency</div>
            <div class="card-value">
                {fmt_ms(avg_latency)}
            </div>
        </div>

        <div class="card">
            <div class="card-label">Avg Connect Time</div>
            <div class="card-value">
                {fmt_ms(avg_connect)}
            </div>
        </div>

        <div class="card">
            <div class="card-label">Data Received</div>
            <div class="card-value">
                {total_received / (1024 * 1024):.2f} MB
            </div>
            <div class="card-sub">
                Sent {total_sent / (1024 * 1024):.2f} MB
            </div>
        </div>

    </div>
</section>


<section class="section">
    <div class="grid two-col">

        <div class="panel">
            <h3>Response Code Distribution</h3>
            {''.join(family_html)}
        </div>

        <div class="panel">
            <h3>Automated Observations</h3>

            <div class="observations">
                {''.join(observation_html)}
            </div>
        </div>

    </div>
</section>


<section class="section">
    <div class="section-title-row">
        <h2>Load Timeline</h2>
        <p>
            Blue = achieved RPM.
            Pink = error percentage in each time bucket.
        </p>
    </div>

    <div class="panel">

        {svg_line_chart(timeline)}

        <div class="legend">
            <span class="legend-item">
                <span class="legend-dot"
                      style="background:#38bdf8"></span>
                Throughput RPM
            </span>

            <span class="legend-item">
                <span class="legend-dot"
                      style="background:#fb7185"></span>
                Error %
            </span>
        </div>

    </div>
</section>


<section class="section">
    <div class="grid two-col">

        <div class="panel">
            <h3>Top Failure Contributors</h3>
            <div class="rank-list">
                {mini_table(top_failures, "failure")}
            </div>
        </div>

        <div class="panel">
            <h3>Slowest Samplers by p95</h3>
            <div class="rank-list">
                {mini_table(slowest, "latency")}
            </div>
        </div>

    </div>
</section>


<section class="section">
    <div class="section-title-row">
        <h2>Sampler Performance Metrics</h2>
        <p>
            Detailed success rate and latency percentiles per sampler.
        </p>
    </div>

    <div class="table-wrap">

        <table>
            <thead>
                <tr>
                    <th>Sampler</th>
                    <th>Dominant Code</th>
                    <th>Total</th>
                    <th>Pass</th>
                    <th>Fail</th>
                    <th>Pass %</th>
                    <th>Avg</th>
                    <th>p50</th>
                    <th>p90</th>
                    <th>p95</th>
                    <th>p99</th>
                    <th>Max</th>
                </tr>
            </thead>

            <tbody>
                {''.join(sampler_table_rows)}
            </tbody>
        </table>

    </div>
</section>


<section class="section">
    <div class="section-title-row">
        <h2>Response Code Breakdown</h2>
        <p>Aggregate result by actual HTTP / transport response.</p>
    </div>

    <div class="table-wrap">

        <table style="min-width:820px;">
            <thead>
                <tr>
                    <th>Code</th>
                    <th>Message</th>
                    <th>Total</th>
                    <th>Pass</th>
                    <th>Fail</th>
                    <th>Pass %</th>
                </tr>
            </thead>

            <tbody>
                {''.join(response_rows)}
            </tbody>
        </table>

    </div>
</section>


<section class="section">
    <div class="section-title-row">
        <h2>Grouped Response Messages & Bodies</h2>
        <p>
            Failed samples grouped by sampler, response code,
            response message, and response body.
        </p>
    </div>

    <div class="table-wrap">

        <table style="min-width:1180px;">
            <thead>
                <tr>
                    <th>Sampler</th>
                    <th>Code</th>
                            <th>Status</th>
                    <th>Response Message</th>
                    <th>Count</th>
                    <th>Normalized Response Body</th>
                </tr>
            </thead>

            <tbody>
                {error_body_table_html}
            </tbody>
        </table>

    </div>

    <p class="note" style="margin-top:12px;">
        Response bodies are captured for failed samples except HTTP 429.
        HTTP 429 remains in counts and response-code analysis, but its
        throttling body is intentionally omitted. For report aggregation,
        SOAP/XML auditTimestamp and messageID values are normalized to
        [DYNAMIC], so otherwise identical error bodies are combined into
        one row with a consolidated count. Other captured bodies are
        truncated to 8,000 characters per sample. Review reports before
        sharing because API responses may contain sensitive data.
    </p>
</section>


<section class="section">
    <div class="grid two-col">

        <div class="panel">
            <h3>Report Files</h3>

            <div class="report-links">
                <a class="report-link"
                   href="index.html">
                    Standard JMeter Dashboard
                </a>

                <a class="report-link"
                   href="smart-summary.csv">
                    CSV Summary
                </a>

                <a class="report-link"
                   href="smart-summary.json">
                    JSON Summary
                </a>
            </div>
        </div>

        <div class="panel">
            <h3>Interpretation Notes</h3>

            <p class="note">
                PASS / FAIL is derived from the JMeter result.jtl
                success field. In the current response-based setup,
                normal 2xx/3xx responses are successful while 4xx/5xx
                and non-HTTP transport failures are unsuccessful.
            </p>

            <p class="note">
                API sample failures are reporting data only and do
                not determine Jenkins pipeline success. Jenkins still
                uses ECS/JMeter runtime execution status.
            </p>

            <p class="note">
                Percentiles are calculated from elapsed response time
                across recorded JMeter samples. Automated observations
                describe measured results; they do not prove root cause.
            </p>
        </div>

    </div>
</section>


<div class="footer">
    Generated automatically from JMeter result.jtl •
    {html.escape(generated_at)}
</div>

</main>
</body>
</html>
"""

    smart_report_path = os.path.join(
        report_dir,
        "smart-detailed-report.html",
    )

    with open(
        smart_report_path,
        "w",
        encoding="utf-8",
    ) as handle:
        handle.write(report_html)

    # --------------------------------------------------------
    # CSV summary
    # --------------------------------------------------------

    csv_path = os.path.join(
        report_dir,
        "smart-summary.csv",
    )

    with open(
        csv_path,
        "w",
        encoding="utf-8",
        newline="",
    ) as handle:

        writer = csv.writer(handle)

        writer.writerow([
            "Sampler",
            "Dominant Response Code",
            "Total Samples",
            "Passed",
            "Failed",
            "Pass %",
            "Average ms",
            "p50 ms",
            "p90 ms",
            "p95 ms",
            "p99 ms",
            "Min ms",
            "Max ms",
            "Received Bytes",
            "Sent Bytes",
        ])

        for row in sampler_rows:
            writer.writerow([
                row["label"],
                row["dominantCode"],
                row["total"],
                row["pass"],
                row["fail"],
                f"{row['passPct']:.4f}",
                f"{row['avg']:.4f}",
                f"{row['p50']:.4f}",
                f"{row['p90']:.4f}",
                f"{row['p95']:.4f}",
                f"{row['p99']:.4f}",
                f"{row['min']:.4f}",
                f"{row['max']:.4f}",
                row["received"],
                row["sent"],
            ])

    # --------------------------------------------------------
    # JSON summary
    # --------------------------------------------------------

    json_path = os.path.join(
        report_dir,
        "smart-summary.json",
    )

    summary_json = {
        "generatedAtUtc": generated_at,
        "testConfiguration": {
            "threads": args.threads,
            "rampUpSeconds": args.ramp_up,
            "durationSeconds": args.duration,
            "throughputRpm": args.throughput_rpm,
        },
        "execution": {
            "actualDurationSeconds": actual_duration_sec,
            "totalSamples": total,
            "passedSamples": passed,
            "failedSamples": failed,
            "passRatePercent": pass_rate,
            "errorRatePercent": error_rate,
            "observedThroughputRpm": actual_rpm,
        },
        "latencyMs": {
            "min": min_elapsed,
            "average": avg_elapsed,
            "p50": median_elapsed,
            "p90": p90,
            "p95": p95,
            "p99": p99,
            "max": max_elapsed,
            "averageLatency": avg_latency,
            "averageConnect": avg_connect,
        },
        "network": {
            "receivedBytes": total_received,
            "sentBytes": total_sent,
        },
        "responseCodeFamilies": dict(
            family_counts
        ),
        "capturedErrorResponsePatterns": [
            {
                "sampler": sampler,
                "responseCode": code,
                "responseMessage": message,
                "successful": successful,
                "responseBody": body,
                "count": count,
            }
            for (
                sampler,
                code,
                message,
                body,
                successful,
            ), count in sorted(
                error_body_counts.items(),
                key=lambda item: -item[1],
            )
        ],
        "samplers": sampler_rows,
        "observations": [
            {
                "title": title,
                "description": description,
                "tone": tone,
            }
            for title, description, tone
            in observations
        ],
    }

    with open(
        json_path,
        "w",
        encoding="utf-8",
    ) as handle:
        json.dump(
            summary_json,
            handle,
            indent=2,
        )

    # --------------------------------------------------------
    # Add a prominent link to normal JMeter index.html
    # --------------------------------------------------------

    index_path = os.path.join(
        report_dir,
        "index.html",
    )

    if os.path.isfile(index_path):

        with open(
            index_path,
            "r",
            encoding="utf-8",
            errors="replace",
        ) as handle:
            index_html = handle.read()

        banner = f"""
        <section style="
            margin:24px;
            padding:22px;
            border-radius:14px;
            border:1px solid #d6dde7;
            background:#f8fafc;
            color:#111827;
        ">
            <h2 style="margin:0 0 8px;">
                Smart Detailed Analysis
            </h2>

            <p style="margin:0 0 14px;">
                Total {total:,} •
                Passed {passed:,} •
                Failed {failed:,} •
                Pass rate {pass_rate:.2f}% •
                Observed throughput {actual_rpm:.2f} RPM •
                p95 {fmt_ms(p95)}
            </p>

            <a href="smart-detailed-report.html"
               style="
                   display:inline-block;
                   padding:10px 15px;
                   border-radius:8px;
                   background:#0f172a;
                   color:#fff;
                   text-decoration:none;
                   font-weight:700;
               ">
                Open Smart Detailed Report
            </a>
        </section>
        """

        if "</body>" in index_html:
            index_html = index_html.replace(
                "</body>",
                banner + "\n</body>",
                1,
            )
        else:
            index_html += banner

        with open(
            index_path,
            "w",
            encoding="utf-8",
        ) as handle:
            handle.write(index_html)

    # --------------------------------------------------------
    # ECS / CloudWatch console summary
    # --------------------------------------------------------

    print("")
    print("============================================================")
    print("SMART JMETER ANALYSIS SUMMARY")
    print("============================================================")

    print("")
    print("Configuration:")
    print(f"  THREADS        : {args.threads}")
    print(f"  RAMP_UP        : {args.ramp_up}s")
    print(f"  DURATION       : {args.duration}s")
    print(f"  THROUGHPUT_RPM : {args.throughput_rpm}")

    print("")
    print("Execution:")
    print(f"  Total Samples  : {total}")
    print(f"  Passed Samples : {passed}")
    print(f"  Failed Samples : {failed}")
    print(f"  Pass Rate      : {pass_rate:.2f}%")
    print(f"  Error Rate     : {error_rate:.2f}%")
    print(f"  Observed RPM   : {actual_rpm:.2f}")

    print("")
    print("Latency:")
    print(f"  Average : {fmt_ms(avg_elapsed)}")
    print(f"  p50     : {fmt_ms(median_elapsed)}")
    print(f"  p90     : {fmt_ms(p90)}")
    print(f"  p95     : {fmt_ms(p95)}")
    print(f"  p99     : {fmt_ms(p99)}")
    print(f"  Max     : {fmt_ms(max_elapsed)}")

    print("")
    print("Response families:")

    for family in family_order:
        print(
            f"  {family:<15}: "
            f"{family_counts.get(family, 0)}"
        )

    print("")
    print("Top failure contributors:")

    for row in top_failures[:5]:
        print(
            f"  {row['fail']:>8} | "
            f"{row['label']}"
        )

    print("")
    print("Slowest samplers by p95:")

    for row in slowest[:5]:
        print(
            f"  {fmt_ms(row['p95']):>10} | "
            f"{row['label']}"
        )

    print("")
    print("Generated report files:")
    print("  report/smart-detailed-report.html")
    print("  report/smart-summary.csv")
    print("  report/smart-summary.json")
    print("============================================================")


if __name__ == "__main__":
    main()
